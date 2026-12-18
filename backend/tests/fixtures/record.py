"""Record real responses for the scraper tests.

Run from backend/ when a site changes and its scraper test needs fresh data:

    uv run python tests/fixtures/record.py                # every source
    uv run python tests/fixtures/record.py ashby dice     # some sources

Each scraper runs its normal fetch() through a recording transport. List
responses are trimmed as they arrive (a few jobs per board), so the scraper only
requests details for those jobs and the fixture files stay small. HTML pages
keep only the <script> tags the Dice parsers read.

Request headers are never saved, so API keys (Peraton) don't end up in the files.
Afterwards, re-check the expected values in tests/test_scraper_fixtures.py.
"""

import asyncio
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import yaml
from bs4 import BeautifulSoup

from job_scraper.config import get_settings
from job_scraper.scrapers import dice, workday
from job_scraper.scrapers.ashby import AshbyScraper
from job_scraper.scrapers.dice import DiceScraper
from job_scraper.scrapers.greenhouse import GreenhouseScraper
from job_scraper.scrapers.hackernews import HackernewsScraper
from job_scraper.scrapers.lever import LeverScraper
from job_scraper.scrapers.peraton import PeratonScraper
from job_scraper.scrapers.registry import CONFIG_PATH
from job_scraper.scrapers.remoteok import RemoteOkScraper
from job_scraper.scrapers.workable import WorkableScraper
from job_scraper.scrapers.workday import WorkdayScraper, parse_workday_url

FIXTURES = Path(__file__).parent
KEEP = 3
# Which companies.yaml Workday entry to record. NVIDIA (entry 0) answers detail
# requests with 429s.
WORKDAY_ENTRY = 4

Trim = Callable[[httpx.Request, Any], Any]


def _keep_first(key: str | None, n: int = KEEP) -> Trim:
    def trim(request: httpx.Request, data: Any) -> Any:
        if key is None:
            return data[:n]
        data[key] = data[key][:n]
        return data

    return trim


def _trim_hackernews(request: httpx.Request, data: Any) -> Any:
    if "/items/" not in request.url.path:
        return data

    children = data["children"]
    # A few posts, at least one with replies (exercises the reply skipping),
    # and replies cut down to one level.
    with_replies = [c for c in children if c.get("children")][:1]
    picked = with_replies + [c for c in children if c not in with_replies][: KEEP - 1]

    for c in picked:
        for reply in c.get("children") or []:
            reply["children"] = []
        c["children"] = (c.get("children") or [])[:1]

    data["children"] = picked
    return data


def _trim_remoteok(request: httpx.Request, data: Any) -> Any:
    return data[: KEEP + 1]  # the legal notice is element 0


def _trim_workday(request: httpx.Request, data: Any) -> Any:
    if request.method == "POST":
        data["jobPostings"] = data["jobPostings"][:KEEP]
        data["total"] = min(data.get("total") or 0, KEEP)
    return data


def _trim_peraton(request: httpx.Request, data: Any) -> Any:
    result = data["results"][0]
    result["hits"] = result["hits"][:KEEP]
    result["found"] = min(result["found"], KEEP)
    return data


def _trim_workable(request: httpx.Request, data: Any) -> Any:
    # Keep every job: the filters and the per-city grouping are what's tested,
    # and these boards are small.
    return data


def _scripts_only(html: str, url: httpx.URL) -> str:
    """Drop everything but the <script> tags the Dice parsers read: the Next.js
    payload on search pages, the JSON-LD on detail pages."""
    soup = BeautifulSoup(html, "lxml")

    def wanted(script) -> bool:
        if "/job-detail/" in url.path:
            return script.get("type") == "application/ld+json"
        return script.get_text().strip().startswith(dice.NEXT_PUSH)

    keep = [str(s) for s in soup.select("script") if wanted(s)]
    return "<html><body>\n" + "\n".join(keep) + "\n</body></html>"


class Recorder(httpx.AsyncBaseTransport):
    def __init__(self, trim: Trim | None):
        self.inner = httpx.AsyncHTTPTransport()
        self.trim = trim
        self.entries: list[dict[str, Any]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle_async_request(request)
        content = await response.aread()
        ctype = response.headers.get("content-type", "")
        entry: dict[str, Any] = {
            "method": request.method,
            "url": str(request.url),
            "status": response.status_code,
            "content_type": ctype.split(";")[0],
        }

        if request.content:
            entry["request_json"] = json.loads(request.content)

        if "json" in ctype:
            data = json.loads(content)
            if self.trim and response.status_code == 200:
                data = self.trim(request, data)
            entry["json"] = data
            content = json.dumps(data).encode()
        else:
            text = content.decode(response.encoding or "utf-8", errors="replace")
            if "html" in ctype:
                text = _scripts_only(text, request.url)
            entry["text"] = text
            content = text.encode()

        self.entries.append(entry)
        headers = [
            (k, v)
            for k, v in response.headers.items()
            if k.lower()
            not in ("content-length", "content-encoding", "transfer-encoding")
        ]
        return httpx.Response(response.status_code, headers=headers, content=content)


async def _record(name: str, run: Callable, trim: Trim | None) -> None:
    recorder = Recorder(trim)

    async with httpx.AsyncClient(transport=recorder, timeout=60) as client:
        postings = await run(client)

    path = FIXTURES / f"{name}.json"
    path.write_text(
        json.dumps(recorder.entries, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"{name}: {len(recorder.entries)} responses, {len(postings)} postings, "
        f"{path.stat().st_size // 1024} KB"
    )


async def _dice(client: httpx.AsyncClient) -> list:
    # One search page and the detail pages of its first few matching jobs.
    scraper = DiceScraper([_config()["dice"][0]])
    dice.MAX_PAGES = 1
    cards = (await scraper._list(client))[:KEEP]
    details = [
        await scraper._detail_or_empty(
            client, c["detailsPageUrl"], asyncio.Semaphore(1)
        )
        for c in cards
    ]
    return [scraper._to_posting(c, d) for c, d in zip(cards, details, strict=True)]


def _config() -> dict:
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


SOURCES: dict[str, tuple[Callable, Trim | None]] = {}


def _setup() -> None:
    cfg = _config()
    workable_cfg = cfg["workable"][0]
    workday.REQUEST_DELAY = 0.5

    SOURCES.update(
        {
            "ashby": (AshbyScraper(cfg["ashby"][0]).fetch, _keep_first("jobs")),
            "greenhouse": (
                GreenhouseScraper(cfg["greenhouse"][0]).fetch,
                _keep_first("jobs"),
            ),
            "lever": (LeverScraper(cfg["lever"][0]).fetch, _keep_first(None)),
            "remoteok": (RemoteOkScraper().fetch, _trim_remoteok),
            "hackernews": (HackernewsScraper().fetch, _trim_hackernews),
            "workable": (
                WorkableScraper(
                    workable_cfg["id"],
                    workable_cfg["company"],
                    workable_cfg.get("filters"),
                ).fetch,
                _trim_workable,
            ),
            "workday": (
                WorkdayScraper(parse_workday_url(cfg["workday"][WORKDAY_ENTRY])).fetch,
                _trim_workday,
            ),
            "dice": (_dice, None),
        }
    )

    settings = get_settings()

    if settings.peraton_api_key:
        SOURCES["peraton"] = (
            PeratonScraper(cfg["peraton"]["host"], settings.peraton_api_key).fetch,
            _trim_peraton,
        )
    else:
        print("PERATON_API_KEY not set; skipping peraton")


async def main(names: list[str]) -> None:
    _setup()
    for name in names or list(SOURCES):
        run, trim = SOURCES[name]
        await _record(name, run, trim)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
