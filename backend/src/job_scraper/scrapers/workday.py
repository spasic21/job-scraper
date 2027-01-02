import asyncio
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import httpx

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, retrying
from job_scraper.scrapers.utility import (
    add_posting,
    clean_description,
    clean_location,
    extract_stack,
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

# Workday's servers sit behind Cloudflare, which answers 429 after only a handful
# of requests per minute from one IP, across all Workday companies. Measured in
# Dec 2026: requests 5 s apart went through; short bursts got 429 that lasted
# minutes. So: one request at a time across every Workday scraper, 5 s apart.
WORKDAY_CONCURRENCY = 1
REQUEST_DELAY = 5.0


class WorkdayRateLimitedError(Exception):
    """Workday answered 429. Not retried: retrying only extends the block."""


class WorkdayLimiter:
    """The concurrency limit, pacing and 429 stop shared by the Workday scrapers
    of one scrape run. get_scrapers() makes a new one per call, so a 429 stops
    Workday for the rest of that run only."""

    def __init__(self) -> None:
        # Created outside a running loop is fine: asyncio primitives bind to the
        # loop that first waits on them, and a limiter lives for one run.
        self._semaphore = asyncio.Semaphore(WORKDAY_CONCURRENCY)
        # Set on the first 429; every later request through this limiter is skipped.
        self.rate_limited = False

    async def request(
        self, client: httpx.AsyncClient, method: str, url: str, **kwargs
    ) -> httpx.Response:
        """Send one Workday request within the shared limit and pace."""

        async with self._semaphore:
            if self.rate_limited:
                raise WorkdayRateLimitedError("skipped: Workday rate-limited this run")

            response = await client.request(
                method, url, headers=HEADERS, timeout=20, **kwargs
            )
            await asyncio.sleep(REQUEST_DELAY)

        if response.status_code == 429:
            self.rate_limited = True
            raise WorkdayRateLimitedError(f"429 from {response.url.host}")

        response.raise_for_status()

        return response


async def _retrying(call):
    # Each attempt goes through WorkdayLimiter.request (shared limit, pacing,
    # 429 stop), so this wraps it rather than using request_with_retry. A 429
    # raises WorkdayRateLimitedError, which isn't retried.
    return await retrying(call, attempts=4, min_wait=5, max_wait=10)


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


class WorkdayScraper(BaseScraper):
    source = "workday"
    # run_scrape sets known_ids (postings with a recent stored description) so only
    # new and a few stale postings cost a detail request.
    wants_known_ids = True

    def __init__(self, config: WorkdayConfig, limiter: WorkdayLimiter | None = None):
        # Pass one limiter to every Workday scraper of a run: Workday's limit is
        # per IP across all companies. Without one, this scraper gets its own.
        self.limiter = limiter or WorkdayLimiter()
        self.company = config.tenant
        self.site = config.site
        self.facets = config.facets
        self.searches = (config.search,) if config.search else DEFAULT_SEARCHES
        self.origin = f"https://{config.tenant}.{config.shard}.myworkdayjobs.com"
        self.api = f"{self.origin}/wday/cxs/{config.tenant}/{config.site}"

    async def _search_page(
        self, client: httpx.AsyncClient, search: str, offset: int
    ) -> dict:
        response = await _retrying(
            lambda: self.limiter.request(
                client,
                "POST",
                f"{self.api}/jobs",
                json={
                    "appliedFacets": self.facets,
                    "limit": PAGE_SIZE,
                    "offset": offset,
                    "searchText": search,
                },
            )
        )

        return response.json()

    # Run each search and return listing items keyed by externalPath, deduplicated
    async def _list(self, client: httpx.AsyncClient) -> dict[str, dict]:
        found: dict[str, dict] = {}
        self.complete = True

        for search in self.searches:
            first = await self._search_page(client, search, 0)
            total = first.get("total")
            wanted = min(total or 0, MAX_JOBS_PER_SEARCH)
            logger.info("workday/%s '%s': %d jobs", self.company, search, wanted)

            pages = [first]

            for offset in range(PAGE_SIZE, wanted, PAGE_SIZE):
                pages.append(await self._search_page(client, search, offset))

            # Distinct jobs in this search: results can shift between pages, and
            # a repeated job would otherwise hide a skipped one. Items without a
            # path can't be saved, so they don't count as read.
            paths: set[str] = set()
            pathless = 0

            for page in pages:
                for item in page.get("jobPostings") or []:
                    path = item.get("externalPath")

                    if path:
                        paths.add(path)
                        found.setdefault(path, item)
                    else:
                        pathless += 1

            read = len(paths)

            if read != total:
                self.complete = False
                logger.warning(
                    "workday/%s '%s': read %d of %s jobs (%d without a link)",
                    self.company,
                    search,
                    read,
                    "unknown" if total is None else total,
                    pathless,
                )

        return found

    async def _detail(self, client: httpx.AsyncClient, path: str) -> dict:
        response = await _retrying(
            lambda: self.limiter.request(client, "GET", f"{self.api}{path}")
        )

        return response.json().get("jobPostingInfo") or {}

    async def _detail_or_none(
        self, client: httpx.AsyncClient, path: str
    ) -> dict | None:
        """The detail page, or None if it was skipped or failed. Those postings
        are built from the listing alone and saved as listing-only."""

        # Known postings keep their stored details, so skip the request.
        if self._posting_id(path) in self.known_ids:
            return None

        try:
            return await self._detail(client, path)
        except WorkdayRateLimitedError:
            # The listing is complete, so the scrape still counts; these
            # postings get their details on a later run.
            return None
        except httpx.HTTPError:
            logger.warning("Workday detail failed: %s%s", self.company, path)

            return None

    def _posting_id(self, path: str) -> str:
        slug = path.rstrip("/").rsplit("/", 1)[-1]

        return f"{self.company}_{slug}"

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        listing = await self._list(client)
        paths = list(listing)
        # Concurrency and pacing are enforced per request by self.limiter.
        details = await asyncio.gather(
            *(self._detail_or_none(client, p) for p in paths)
        )
        self.listing_only_ids = frozenset(
            self._posting_id(path) for path, info in zip(paths, details) if info is None
        )

        if self.limiter.rate_limited:
            logger.warning(
                "workday/%s: rate-limited; some new postings saved without details",
                self.company,
            )

        postings: list[JobPosting] = []

        for path, info in zip(paths, details):
            item = listing[path]
            info = info or {}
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
            # Listing items only have "postedOn" ("Posted 7 Days Ago"); the detail
            # page has the date. Skipped details leave it None, and the upsert
            # keeps a stored posted_at.
            posted_at = to_utc_iso(info.get("startDate"))

            add_posting(
                postings,
                self.label,
                posting_id=self._posting_id(path),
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

        logger.info("workday/%s: %d postings", self.company, len(postings))

        return postings
