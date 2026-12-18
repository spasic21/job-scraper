import asyncio
import json
import logging
import re
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlsplit, urlunparse

import httpx
from bs4 import BeautifulSoup

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, request_with_retry
from job_scraper.scrapers.utility import (
    clean_description,
    extract_stack,
    to_utc_iso,
)

logger = logging.getLogger(__name__)

HEADERS = {"Accept": "text/html", "User-Agent": "Mozilla/5.0"}
DEFAULT_SEARCHES = ("java", "python", "react")
MAX_PAGES = 10
DETAIL_CONCURRENCY = 2
NEXT_PUSH = "self.__next_f.push("
MAX_REDIRECTS = 5

# /jobs (filters only) or Dice's path-based keyword pages like /jobs/q-java-jobs.
# robots.txt disallows only the query-string form: /jobs?q=...
ALLOWED_PATH = re.compile(r"^/jobs(?:/q-[^/]+-jobs)?/?$")


def _job_list(page_html: str) -> dict[str, Any] | None:
    """Extract the jobList object Next.js embeds in the search page."""

    soup = BeautifulSoup(page_html, "lxml")
    chunks: list[str] = []

    for script in soup.select("script"):
        text = script.get_text().strip()

        if not text.startswith(NEXT_PUSH):
            continue

        try:
            arr = json.loads(text.removeprefix(NEXT_PUSH).rstrip(";").removesuffix(")"))
        except json.JSONDecodeError:
            continue

        if len(arr) > 1 and isinstance(arr[1], str):
            chunks.append(arr[1])

    payload = "".join(chunks)
    key = '"jobList":'
    start = payload.find(key)

    if start == -1:
        return None

    job_list, _ = json.JSONDecoder().raw_decode(payload, start + len(key))

    return job_list if isinstance(job_list, dict) else None


def _job_posting_ld(page_html: str) -> dict[str, Any] | None:
    """Extract the schema.org JobPosting from a detail page."""

    soup = BeautifulSoup(page_html, "lxml")

    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text(), strict=False)
        except json.JSONDecodeError as exception:
            logger.warning(
                "Invalid JSON-LD (%s): %r",
                exception,
                script.get_text()[max(0, exception.pos - 60) : exception.pos + 60],
            )
            continue

        items = data if isinstance(data, list) else data.get("@graph", [data])

        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item

    return None


class DiceRedirectError(httpx.HTTPError):
    """A Dice page redirected off dice.com, or redirected too many times."""


def _is_dice_url(url: Any) -> bool:
    """detailsPageUrl comes from the search results and gets fetched, so only
    follow it to dice.com. Anything else could point the scraper at internal
    addresses (e.g. the Ollama API on localhost)."""

    if not isinstance(url, str):
        return False

    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False

    host = (parts.hostname or "").lower()

    return parts.scheme.lower() == "https" and (
        host == "dice.com" or host.endswith(".dice.com")
    )


def _with_page(url: str, page: int) -> str:
    parts = urlparse(url)
    query = dict(parse_qsl(parts.query))
    query["page"] = str(page)

    return urlunparse(parts._replace(query=urlencode(query)))


class DiceScraper(BaseScraper):
    source = "dice"
    closes_unseen = (
        False  # "posted today" results roll over daily; close_stale handles closing
    )

    def __init__(
        self, search_urls: list[str], searches: tuple[str, ...] = DEFAULT_SEARCHES
    ):
        for url in search_urls:
            parts = urlparse(url)

            if not ALLOWED_PATH.match(parts.path) or "q" in parse_qs(
                parts.query, keep_blank_values=True
            ):
                raise ValueError(
                    f"URL not allowed by Dice's robots.txt (no ?q= searches): {url}"
                )

        self.search_urls = search_urls
        self.keywords = re.compile(
            rf"\b(?:{'|'.join(map(re.escape, searches))})\b", re.IGNORECASE
        )

    async def _get_page(self, client: httpx.AsyncClient, url: str) -> httpx.Response:
        # Redirects are followed by hand so each target gets the same dice.com
        # check as detailsPageUrl; automatic redirects could lead anywhere.
        for _ in range(MAX_REDIRECTS + 1):
            try:
                # Slower backoff than the API scrapers: these are HTML pages on
                # a site that blocks aggressive clients.
                return await request_with_retry(
                    client,
                    "GET",
                    url,
                    headers=HEADERS,
                    follow_redirects=False,
                    min_wait=5,
                    max_wait=60,
                )
            except httpx.HTTPStatusError as e:
                # raise_for_status raises on 3xx too (not retried).
                location = e.response.headers.get("location")

                if not e.response.is_redirect or not location:
                    raise

                target = str(e.response.url.join(location))

                if not _is_dice_url(target):
                    raise DiceRedirectError(
                        f"{url} redirects off dice.com to {target!r}"
                    ) from None

                url = target

        raise DiceRedirectError(f"More than {MAX_REDIRECTS} redirects, last to {url}")

    async def _search_page(
        self, client: httpx.AsyncClient, url: str, page: int
    ) -> dict[str, Any] | None:
        response = await self._get_page(client, _with_page(url, page))
        job_list = _job_list(response.text)

        if job_list is None:
            logger.warning(
                "%s: no jobList on %s page %d (page layout changed?)",
                self.label,
                url,
                page,
            )

        return job_list

    async def _detail(self, client: httpx.AsyncClient, url: str) -> dict[str, Any]:
        response = await self._get_page(client, url)
        ld = _job_posting_ld(response.text)

        if ld is None:
            logger.warning(
                "%s: no JobPosting JSON-LD on %s (%d chars)",
                self.label,
                url,
                len(response.text),
            )

        return ld or {}

    async def _detail_or_empty(
        self, client: httpx.AsyncClient, url: str, semaphore: asyncio.Semaphore
    ) -> dict[str, Any]:
        async with semaphore:
            try:
                return await self._detail(client, url)
            except httpx.HTTPError as e:
                logger.warning("%s: detail fetch failed for %s: %s", self.label, url, e)

                return {}

    async def _list(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        cards: dict[str, dict[str, Any]] = {}

        for url in self.search_urls:
            for page in range(1, MAX_PAGES + 1):
                job_list = await self._search_page(client, url, page)

                if not job_list or not job_list["data"]:
                    break

                for card in job_list["data"]:
                    if not _is_dice_url(card.get("detailsPageUrl")):
                        logger.warning(
                            "%s: skipping %s, detailsPageUrl is not on dice.com: %r",
                            self.label,
                            card.get("guid"),
                            card.get("detailsPageUrl"),
                        )
                        continue

                    if self.keywords.search(
                        f"{card['title']} {card.get('summary', '')}"
                    ):
                        cards.setdefault(card["guid"], card)

                if page >= job_list["meta"].get("pageCount", 0):
                    break

        return list(cards.values())

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        cards = await self._list(client)
        semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)
        details = await asyncio.gather(
            *(
                self._detail_or_empty(client, card["detailsPageUrl"], semaphore)
                for card in cards
            )
        )

        logger.info("%s: %d matching postings", self.label, len(cards))

        return [
            self._to_posting(card, detail)
            for card, detail in zip(cards, details, strict=True)
        ]

    def _to_posting(self, card: dict[str, Any], detail: dict[str, Any]) -> JobPosting:
        description = clean_description(detail.get("description"))
        salary = (card.get("salary") or "").replace("$$", "$")
        location = (card.get("jobLocation") or {}).get("displayName") or "United States"
        remote = bool(card.get("isRemote"))
        stack = extract_stack(description or card.get("summary") or "")
        posted_at = to_utc_iso(card.get("postedDate"))

        return JobPosting(
            posting_id=f"dice_{card['guid']}",
            source=self.source,
            company=card["companyName"],
            title=card["title"],
            job_url=card["detailsPageUrl"],
            apply_url=None,  # robots.txt disallows /apply-redirect
            location=f"Remote ({location})" if remote else location,
            remote=remote,
            workplace_type=", ".join(card.get("workplaceTypes") or []) or None,
            compensation=None if salary in ("", "Depends on Experience") else salary,
            stack=stack,
            description=description,
            posted_at=posted_at,
        )
