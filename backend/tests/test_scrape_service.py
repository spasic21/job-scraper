"""#8: scrape orchestration lives in services/scrape.py.
#9: its storage calls run off the event loop, one at a time."""

import asyncio
import logging
import threading

import httpx
import pytest
from factories import make_extraction

from job_scraper import storage
from job_scraper.scrapers.base import BaseScraper
from job_scraper.scrapers.hackernews import HackernewsScraper
from job_scraper.services import scrape


class _KeepOpen:
    """The test's connection; the Database's close() mustn't close it."""

    def __init__(self, conn):
        self._conn = conn

    def close(self):
        pass

    # `with conn:` looks these up on the class, not through __getattr__.
    def __enter__(self):
        return self._conn.__enter__()

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _run_enrich(conn, posting, source):
    async def run():
        db = scrape.Database(_KeepOpen(conn))
        try:
            return await scrape.enrich(db, None, source, [posting])
        finally:
            db.close()

    return asyncio.run(run())


def test_enrich_uses_the_source_it_is_given(conn, posting, monkeypatch):
    # A cached extraction under the posting's own source, not "hackernews".
    storage.save_extractions(
        conn,
        "ashby",
        {
            posting.posting_id: make_extraction(
                company="Acme Corp", title="Staff Engineer"
            )
        },
    )

    async def no_llm(llm, texts, on_result):
        assert texts == {}  # everything was cached
        return {}

    monkeypatch.setattr(scrape, "extract_batch", no_llm)

    [out] = _run_enrich(conn, posting, "ashby")

    assert (out.company, out.title) == ("Acme Corp", "Staff Engineer")


def test_enrich_keeps_the_scraper_stack_when_extraction_has_none(
    conn, posting, monkeypatch
):
    storage.save_extractions(
        conn,
        "ashby",
        {posting.posting_id: make_extraction(stack=[])},
    )

    async def no_llm(llm, texts, on_result):
        return {}

    monkeypatch.setattr(scrape, "extract_batch", no_llm)

    [out] = _run_enrich(conn, posting, "ashby")

    assert out.stack == ["Java", "Spring Boot"]


def test_enrich_adds_extracted_stack_to_the_scraper_stack(conn, posting, monkeypatch):
    storage.save_extractions(
        conn,
        "ashby",
        {posting.posting_id: make_extraction(stack=["java", "Go", "go"])},
    )

    async def no_llm(llm, texts, on_result):
        return {}

    monkeypatch.setattr(scrape, "extract_batch", no_llm)

    [out] = _run_enrich(conn, posting, "ashby")

    # "Spring Boot" stays though the LLM missed it; "java" is a duplicate
    assert out.stack == ["Java", "Spring Boot", "Go"]


def test_enrich_saves_fresh_extractions(conn, posting, monkeypatch):
    async def extract(llm, texts, on_result):
        extracted = make_extraction(company="Fresh Co")
        await on_result(posting.posting_id, extracted)
        return {posting.posting_id: extracted}

    monkeypatch.setattr(scrape, "extract_batch", extract)

    _run_enrich(conn, posting, "ashby")

    saved = storage.get_extractions(conn, "ashby", [posting.posting_id])
    assert saved[posting.posting_id].company == "Fresh Co"


def test_run_scrape_storage_calls_run_off_the_event_loop(conn, posting, monkeypatch):
    calls: list[tuple[str, int]] = []
    in_flight = [0]
    overlapped = [False]

    def watch(name):
        real = getattr(storage, name)

        def wrapper(*args, **kwargs):
            try:
                asyncio.get_running_loop()
                on_loop = True
            except RuntimeError:
                on_loop = False
            assert not on_loop, f"{name} ran on the event loop"

            in_flight[0] += 1
            overlapped[0] |= in_flight[0] > 1
            try:
                calls.append((name, threading.get_ident()))
                return real(*args, **kwargs)
            finally:
                in_flight[0] -= 1

        monkeypatch.setattr(storage, name, wrapper)

    for name in (
        "count_open",
        "save_postings",
        "close_unseen",
        "close_stale",
        "count_new_since",
    ):
        watch(name)

    class Board(BaseScraper):
        source = "ashby"

        def __init__(self, company):
            self.company = company

        async def fetch(self, client):
            await asyncio.sleep(0)
            return [
                posting.model_copy(
                    update={"company": self.company, "posting_id": self.company}
                )
            ]

    monkeypatch.setattr(
        scrape, "get_scrapers", lambda settings: [Board(c) for c in "abcde"]
    )
    monkeypatch.setattr(storage, "get_connection", lambda: _KeepOpen(conn))

    async def run():
        async with httpx.AsyncClient() as http:
            return await scrape.run_scrape(http, llm=None)

    result = asyncio.run(run())

    assert result["scraped"] == {f"ashby/{c}": 1 for c in "abcde"}
    assert {name for name, _ in calls} >= {
        "save_postings",
        "close_stale",
        "count_new_since",
    }
    # One database thread for the whole scrape, and never two calls at once.
    assert len({tid for _, tid in calls}) == 1
    assert threading.get_ident() not in {tid for _, tid in calls}
    assert not overlapped[0]


def _scrape_with(conn, monkeypatch, scraper):
    monkeypatch.setattr(scrape, "get_scrapers", lambda settings: [scraper])
    monkeypatch.setattr(storage, "get_connection", lambda: _KeepOpen(conn))

    async def no_llm(llm, texts, on_result):
        return {}

    monkeypatch.setattr(scrape, "extract_batch", no_llm)

    async def run():
        async with httpx.AsyncClient() as http:
            return await scrape.run_scrape(http, llm=None)

    return asyncio.run(run())


def _open_ids(conn, source):
    return {
        r[0]
        for r in conn.execute(
            "SELECT posting_id FROM postings WHERE source = ? AND closed_at IS NULL",
            (source,),
        )
    }


def test_smaller_new_hackernews_thread_closes_the_previous_one(
    conn, posting, monkeypatch
):
    # #26: early in a month the new thread is much smaller than last month's.
    def hn(posting_id):
        return posting.model_copy(
            update={"source": "hackernews", "posting_id": posting_id}
        )

    storage.save_postings(conn, [hn(f"old-{i}") for i in range(10)])

    class NewThread(HackernewsScraper):
        async def fetch(self, client):
            return [hn("new-1")]

    _scrape_with(conn, monkeypatch, NewThread())

    assert _open_ids(conn, "hackernews") == {"new-1"}


def test_much_smaller_result_still_closes_nothing_by_default(
    conn, posting, monkeypatch
):
    def ashby(posting_id):
        return posting.model_copy(update={"company": "acme", "posting_id": posting_id})

    storage.save_postings(conn, [ashby(f"old-{i}") for i in range(10)])

    class Partial(BaseScraper):
        source, company = "ashby", "acme"

        async def fetch(self, client):
            return [ashby("new-1")]

    _scrape_with(conn, monkeypatch, Partial())

    assert len(_open_ids(conn, "ashby")) == 11


@pytest.mark.parametrize(("complete", "still_open"), [(False, 10), (True, 8)])
def test_incomplete_listing_closes_nothing(
    conn, posting, monkeypatch, caplog, complete, still_open
):
    # #36: 8 of 10 is above min_close_ratio, so only `complete` blocks closing.
    postings = [
        posting.model_copy(update={"company": "acme", "posting_id": f"job-{i}"})
        for i in range(10)
    ]
    storage.save_postings(conn, postings)

    class Board(BaseScraper):
        source, company = "ashby", "acme"

        async def fetch(self, client):
            self.complete = complete
            return postings[:8]

    with caplog.at_level(logging.WARNING):
        _scrape_with(conn, monkeypatch, Board())

    assert len(_open_ids(conn, "ashby")) == still_open
    assert ("ashby/acme: listing was incomplete" in caplog.text) is not complete


@pytest.mark.parametrize("dismissed", [False, True])
def test_partial_listing_reuses_the_id_of_a_merged_role(
    conn, posting, monkeypatch, dismissed
):
    # Copy "a" is the stored one; a partial run only reads copy "b".
    a = posting.model_copy(update={"posting_id": "a", "location": "Remote (NY, LA)"})
    b = posting.model_copy(update={"posting_id": "b", "location": "Remote (LA)"})
    storage.save_postings(conn, [a])
    storage.set_dismissed(conn, "ashby", "a", dismissed)

    class Board(BaseScraper):
        source, company, merges_copies = "ashby", "Acme", True

        async def fetch(self, client):
            self.complete = False
            return [b]

    before = storage.get_posting(conn, "ashby", "a")
    summary = _scrape_with(conn, monkeypatch, Board())

    assert _open_ids(conn, "ashby") == {"a"}
    assert summary["new_postings"] == 0
    assert storage.get_posting(conn, "ashby", "a").location == before.location
    assert len(storage.search_postings(conn)) == (0 if dismissed else 1)
    last_seen = conn.execute("SELECT last_seen FROM postings").fetchone()[0]
    assert last_seen > summary["started"]


def test_complete_listing_replaces_a_merged_role_whose_copy_is_gone(
    conn, posting, monkeypatch
):
    storage.save_postings(conn, [posting.model_copy(update={"posting_id": "a"})])

    class Board(BaseScraper):
        source, company, merges_copies = "ashby", "Acme", True

        async def fetch(self, client):
            return [posting.model_copy(update={"posting_id": "b"})]

    _scrape_with(conn, monkeypatch, Board())

    assert _open_ids(conn, "ashby") == {"b"}
