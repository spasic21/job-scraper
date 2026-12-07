import asyncio
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import (
    clean_description,
    clean_location,
    extract_stack,
    is_retryable,
    to_utc_iso,
)

logger = logging.getLogger(__name__)

PAGE_SIZE = 20
MAX_JOBS_PER_SEARCH = 400
DEFAULT_SEARCHES = ("java", "react", "python")
HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "en-US",
    "User-Agent": "Mozilla/5.0",
}

HOST = re.compile(r"^([\w-]+)\.(wd\d+)\.myworkdayjobs\.com$")
LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
LOCATION_COUNT = re.compile(r"^\d+ Locations?$")

WORKDAY_CONCURRENCY = asyncio.Semaphore(2)  # Limit concurrent Workday requests to avoid rate limiting
REQUEST_DELAY = 0.5

@dataclass
class WorkdayConfig:
    tenant: str
    shard: str
    site: str
    search: str = ""
    facets: dict[str, list[str]] = field(default_factory=dict)


def parse_workday_url(url: str) -> WorkdayConfig | None:
    parsed = urlparse(url)
    host = HOST.match(parsed.netloc)

    if not host:
        return None

    segments = [s for s in parsed.path.split("/") if s and not LOCALE.match(s)]

    if not segments:
        return None

    params = parse_qs(parsed.query)
    search = params.pop("q", [""])[0]

    return WorkdayConfig(
        tenant=host.group(1),
        shard=host.group(2),
        site=segments[0],
        search=search,
        facets=params,
    )


class WorkdayScraper:
    source = "workday"

    def __init__(self, config: WorkdayConfig):
        self.company = config.tenant
        self.site = config.site
        self.facets = config.facets
        self.searches = (config.search,) if config.search else DEFAULT_SEARCHES
        self.origin = f"https://{config.tenant}.{config.shard}.myworkdayjobs.com"
        self.api = f"{self.origin}/wday/cxs/{config.tenant}/{config.site}"

    @property
    def label(self) -> str:
        return f"{self.source}/{self.company}"

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(4),
        wait=wait_exponential(min=5, max=10),
        reraise=True,
    )
    async def _search_page(
        self, client: httpx.AsyncClient, search: str, offset: int
    ) -> dict:
        async with WORKDAY_CONCURRENCY:
            response = await client.post(
                f"{self.api}/jobs",
                json={
                    "appliedFacets": self.facets,
                    "limit": PAGE_SIZE,
                    "offset": offset,
                    "searchText": search,
                },
                headers=HEADERS,
                timeout=20,
            )
            await asyncio.sleep(REQUEST_DELAY)  # Delay to avoid rate limiting

        response.raise_for_status()

        return response.json()

    # Run each search and return listing items keyed by externalPath, deduplicated
    async def _list(self, client: httpx.AsyncClient) -> dict[str, dict]:
        found: dict[str, dict] = {}

        for search in self.searches:
            first = await self._search_page(client, search, 0)
            total = min(first.get("total") or 0, MAX_JOBS_PER_SEARCH)
            logger.info("workday/%s '%s': %d jobs", self.company, search, total)

            pages = [first]

            for offset in range(PAGE_SIZE, total, PAGE_SIZE):
                pages.append(await self._search_page(client, search, offset))

            for page in pages:
                for item in page.get("jobPostings") or []:
                    path = item.get("externalPath")

                    if path:
                        found.setdefault(path, item)

        return found

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(4),
        wait=wait_exponential(min=5, max=10),
        reraise=True,
    )
    async def _detail(self, client: httpx.AsyncClient, path: str) -> dict:
        async with WORKDAY_CONCURRENCY:
            response = await client.get(f"{self.api}{path}", headers=HEADERS, timeout=20)
            await asyncio.sleep(REQUEST_DELAY)  # Delay to avoid rate limiting

        response.raise_for_status()

        return response.json().get("jobPostingInfo") or {}

    async def _detail_or_empty(
        self, client: httpx.AsyncClient, sem: asyncio.Semaphore, path: str
    ) -> dict:
        async with sem:
            try:
                return await self._detail(client, path)
            except httpx.HTTPError:
                logger.warning("Workday detail failed: %s%s", self.company, path)

                return {}

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        listing = await self._list(client)
        paths = list(listing)
        sem = asyncio.Semaphore(3)
        details = await asyncio.gather(
            *(self._detail_or_empty(client, sem, p) for p in paths)
        )

        postings: list[JobPosting] = []

        for path, info in zip(paths, details):
            item = listing[path]
            description = clean_description(info.get("jobDescription"))
            locations = [info.get("location"), *(info.get("additionalLocations") or [])]
            listing_location = item.get("locationsText")

            if listing_location and LOCATION_COUNT.match(listing_location):
                listing_location = None

            job_url = info.get("externalUrl") or f"{self.origin}/{self.site}{path}"
            apply_url = (
                f"{job_url.rstrip('/')}/apply" if info.get("canApply", True) else None
            )

            location = clean_location(
                "; ".join(loc for loc in locations if loc) or listing_location
            )
            remote_type = info.get("remoteType")
            remote = (
                "remote" in (remote_type or "").lower()
                or "remote" in (location or "").lower()
            )
            slug = path.rstrip("/").rsplit("/", 1)[-1]
            posted_at = to_utc_iso(item.get("created_at"))

            postings.append(
                JobPosting(
                    posting_id=f"{self.company}_{slug}",
                    source=self.source,
                    company=self.company,
                    title=item.get("title") or info.get("title") or "",
                    job_url=job_url,
                    apply_url=apply_url,
                    description=description,
                    location=location,
                    stack=extract_stack(description),
                    remote=remote,
                    workplace_type=remote_type,
                    posted_at=posted_at,
                )
            )

        logger.info("workday/%s: %d postings", self.company, len(postings))

        return postings
