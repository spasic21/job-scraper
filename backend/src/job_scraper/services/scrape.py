"""Scrape orchestration: run every scraper, save and close postings, and
enrich Hacker News postings with LLM extraction."""

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Concatenate

import httpx

from job_scraper import storage
from job_scraper.config import Settings
from job_scraper.llm.client import LLM
from job_scraper.llm.extraction import extract_batch
from job_scraper.models import JobPosting
from job_scraper.scrapers.base import Scraper
from job_scraper.scrapers.registry import get_scrapers

logger = logging.getLogger(__name__)


class Database:
    """A scrape's connection, used off the event loop.

    Storage calls block, so each runs on a worker thread instead of stalling
    every other request. They all go through one thread, one at a time:
    concurrent scrapers share this connection, and sqlite3 transactions on one
    connection must not interleave.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="scrape-db"
        )

    @classmethod
    async def open(cls) -> Database:
        return cls(await asyncio.to_thread(storage.get_connection))

    async def run[**P, T](
        self,
        fn: Callable[Concatenate[sqlite3.Connection, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Await `fn(conn, *args, **kwargs)` on the database thread."""
        loop = asyncio.get_running_loop()

        return await loop.run_in_executor(
            self._executor, partial(fn, self._conn, *args, **kwargs)
        )

    def close(self) -> None:
        # Queued behind any call still running (e.g. after a cancelled scrape),
        # so the connection isn't closed under it.
        self._executor.submit(self._conn.close)
        self._executor.shutdown(wait=False)


def merge_stacks(keywords: list[str] | None, extracted: list[str]) -> list[str]:
    """The scraper's keyword matches plus any other names the LLM found.

    The UI's stack filter needs the keyword names exactly, and the LLM may write
    them differently ("React.js") or miss one, so those always stay."""

    merged: dict[str, str] = {}

    for name in [*(keywords or []), *extracted]:
        merged.setdefault(name.lower(), name)

    return list(merged.values())


async def enrich(
    db: Database, llm: LLM, source: str, postings: list[JobPosting]
) -> list[JobPosting]:
    """Fill in fields from LLM extraction (cached per posting) and drop
    postings the model says aren't job posts."""
    ids = [p.posting_id for p in postings]
    cached = await db.run(storage.get_extractions, source, ids)

    missing = {
        p.posting_id: p.description
        for p in postings
        if p.posting_id not in cached and p.description
    }

    logger.info("extraction: %d cached, %d to extract", len(cached), len(missing))

    fresh = await extract_batch(
        llm,
        missing,
        on_result=lambda posting_id, extraction: db.run(
            storage.save_extractions, source, {posting_id: extraction}
        ),
    )

    extractions = {**cached, **fresh}
    out: list[JobPosting] = []

    for p in postings:
        extraction = extractions.get(p.posting_id)

        if extraction is None:
            out.append(p)
            continue

        if not extraction.is_job_posting:
            continue

        out.append(
            p.model_copy(
                update={
                    "company": extraction.company or p.company,
                    "title": extraction.title or p.title,
                    "location": extraction.location or p.location,
                    "compensation": extraction.compensation or p.compensation,
                    "stack": merge_stacks(p.stack, extraction.stack),
                    "remote": extraction.remote
                    if extraction.remote is not None
                    else p.remote,
                }
            )
        )

    return out


async def run_scrape(
    client: httpx.AsyncClient, llm: LLM, settings: Settings | None = None
) -> dict:
    db = await Database.open()

    try:
        started = storage.now()
        scrapers = get_scrapers(settings)
        semaphore = asyncio.Semaphore(5)

        async def scrape_one(scraper: Scraper) -> tuple[str, int]:
            try:
                company = scraper.company

                # Scrapers with rate-limited detail pages skip the ones
                # already stored, except a few stale ones (Workday).
                if scraper.wants_known_ids:
                    scraper.known_ids = await db.run(
                        storage.ids_with_description, scraper.source, company
                    )

                async with semaphore:
                    postings = await scraper.fetch(client)

                if scraper.source == "hackernews":
                    postings = await enrich(db, llm, scraper.source, postings)

                previously_open = await db.run(
                    storage.count_open, scraper.source, company
                )

                listing_only = scraper.listing_only_ids

                # A partial listing can miss the copy a role is stored under.
                # Mark the stored role seen instead of saving it twice.
                if scraper.merges_copies and not scraper.complete:
                    copies = await db.run(
                        storage.match_open_copies, scraper.source, company, postings
                    )
                    postings = [
                        p.model_copy(
                            update={
                                "posting_id": copies.get(p.posting_id, p.posting_id)
                            }
                        )
                        for p in postings
                    ]
                    listing_only = listing_only | frozenset(copies.values())

                await db.run(storage.save_postings, postings, listing_only)

                if scraper.closes_unseen and not scraper.complete:
                    logger.warning(
                        "%s: listing was incomplete; not closing unseen postings",
                        scraper.label,
                    )
                elif (
                    scraper.closes_unseen
                    and postings
                    and len(postings) >= previously_open * scraper.min_close_ratio
                ):
                    closed = await db.run(
                        storage.close_unseen, scraper.source, company, started
                    )

                    if closed:
                        logger.info("%s: closed %d postings", scraper.label, closed)
                elif previously_open:
                    logger.warning(
                        "%s: returned %d postings but %d were open; not closing any",
                        scraper.label,
                        len(postings),
                        previously_open,
                    )

                return scraper.label, len(postings)
            except Exception:
                logger.exception("Scraper failed: %s", scraper.label)
                raise

        fetched = await asyncio.gather(
            *(scrape_one(s) for s in scrapers), return_exceptions=True
        )

        # Don't close postings that a failed scraper couldn't check.
        failed = [
            (s.source, s.company)
            for s, result in zip(scrapers, fetched)
            if isinstance(result, BaseException)
        ]
        stale = await db.run(storage.close_stale, days=30, skip=failed)

        if stale:
            logger.info("Closed %d postings not seen in 30 days", stale)

        results: dict[str, int] = {}

        for scraper, result in zip(scrapers, fetched):
            if isinstance(result, BaseException):
                results[scraper.label] = -1
            else:
                label, count = result
                results[label] = count

        return {
            "scraped": results,
            "new_postings": await db.run(storage.count_new_since, started),
            "started": started,
            "closed": stale,
        }
    finally:
        db.close()
