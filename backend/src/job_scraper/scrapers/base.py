from collections.abc import Awaitable, Callable
from typing import Any, ClassVar, Protocol, runtime_checkable

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import is_retryable


@runtime_checkable
class Scraper(Protocol):
    """What run_scrape needs from a scraper."""

    source: str
    # One company's board (Ashby, Lever, ...), or None for a whole source
    # (Hacker News, RemoteOK, Dice). Scopes count_open / close_unseen.
    company: str | None
    # False when a run doesn't see every open posting (e.g. Dice's "posted
    # today" results), so missing postings mustn't be closed.
    closes_unseen: bool
    # run_scrape closes unseen postings only if a run returned at least this
    # share of the postings open before it, so a partial scrape (e.g. a page
    # that failed quietly) doesn't close the rest. 0 for scrapers that return
    # everything or raise, so a smaller result is real.
    min_close_ratio: float
    # True if run_scrape should set known_ids before fetch().
    wants_known_ids: bool
    # posting_ids that already have a recent stored description.
    known_ids: frozenset[str]
    # Set by fetch(): posting_ids built from a listing alone (detail page
    # skipped or failed). run_scrape saves them without overwriting the stored
    # details, only marking them seen.
    listing_only_ids: frozenset[str]
    # Set by fetch(): False when the scraper knows its listing is partial, so
    # unseen postings mustn't be closed.
    complete: bool
    # True if fetch() merges copies of a role into one posting with the id of
    # one copy. A partial listing can miss that copy, so run_scrape then reuses
    # the id the role is already stored under.
    merges_copies: bool

    @property
    def label(self) -> str: ...

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]: ...


class BaseScraper:
    """Defaults for the Scraper protocol. Subclasses set `source` and, for
    per-company boards, `company`."""

    source: ClassVar[str]
    company: str | None = None
    closes_unseen: bool = True
    min_close_ratio: float = 0.5
    wants_known_ids: ClassVar[bool] = False
    known_ids: frozenset[str] = frozenset()
    listing_only_ids: frozenset[str] = frozenset()
    complete: bool = True
    merges_copies: ClassVar[bool] = False

    @property
    def label(self) -> str:
        return f"{self.source}/{self.company}" if self.company else self.source


async def retrying[T](
    call: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    min_wait: float = 1,
    max_wait: float = 10,
) -> T:
    """Await `call()`, retrying connection errors, 429 and 5xx with
    exponential backoff. Anything else (4xx, parse errors) raises at once."""

    async for attempt in AsyncRetrying(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(attempts),
        wait=wait_exponential(min=min_wait, max=max_wait),
        reraise=True,
    ):
        with attempt:
            return await call()

    raise AssertionError("unreachable: reraise=True")


async def request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    attempts: int = 3,
    min_wait: float = 1,
    max_wait: float = 10,
    **kwargs: Any,
) -> httpx.Response:
    """Send a request with `retrying`; raises for 4xx/5xx statuses."""

    async def send() -> httpx.Response:
        response = await client.request(method, url, **kwargs)
        response.raise_for_status()
        return response

    return await retrying(send, attempts=attempts, min_wait=min_wait, max_wait=max_wait)


async def get_json(client: httpx.AsyncClient, url: str, **kwargs: Any) -> Any:
    """GET `url` with request_with_retry and return the parsed JSON."""

    response = await request_with_retry(client, "GET", url, **kwargs)

    return response.json()
