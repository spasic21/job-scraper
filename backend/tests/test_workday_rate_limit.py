"""Workday rate limiting (#15): no retry storms on 429, skip known details, keep
stored descriptions, and don't close postings a failed scraper couldn't check."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from job_scraper import storage
from job_scraper.config import Settings
from job_scraper.models import JobPosting
from job_scraper.scrapers import registry, workday
from job_scraper.scrapers.base import BaseScraper
from job_scraper.scrapers.workday import (
    WorkdayLimiter,
    WorkdayRateLimitedError,
    WorkdayScraper,
    parse_workday_url,
)
from job_scraper.services import scrape as scrape_service


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch):
    monkeypatch.setattr(workday, "REQUEST_DELAY", 0)


def _scraper(tenant: str = "acme", limiter: WorkdayLimiter | None = None):
    config = parse_workday_url(
        f"https://{tenant}.wd1.myworkdayjobs.com/careers?q=python"
    )
    assert config is not None
    return WorkdayScraper(config, limiter)


class FakeWorkday:
    """Serves 3 listings per search; answers 429 to the request numbers in
    `rate_limit_on` (1-based). Records every request."""

    def __init__(
        self,
        rate_limit_on: set[int] = frozenset(),
        detail: dict | None = None,
        total: int | None = 3,
        pathless: int = 0,
    ):
        self.total = total
        self.pathless = pathless
        self.rate_limit_on = rate_limit_on
        self.detail = detail or {"jobDescription": "<p>Python role</p>"}
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(f"{request.method} {request.url.path}")

        if len(self.requests) in self.rate_limit_on:
            return httpx.Response(429, text="<html><body></body></html>")

        if request.method == "POST":
            tenant = request.url.host.split(".")[0]
            assert json.loads(request.content)["searchText"] == "python"
            return httpx.Response(
                200,
                json={
                    "total": self.total,
                    "jobPostings": [
                        {
                            "title": f"Dev {i}",
                            "externalPath": f"/job/{tenant}-{i}",
                            "locationsText": "2 Locations",
                        }
                        for i in range(3)
                    ]
                    + [{"title": "No link"}] * self.pathless,
                },
            )

        return httpx.Response(200, json={"jobPostingInfo": self.detail})


def _run(fake: FakeWorkday, *scrapers: WorkdayScraper):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)) as c:
            return await asyncio.gather(
                *(s.fetch(c) for s in scrapers), return_exceptions=True
            )

    return asyncio.run(go())


def test_normal_run_fetches_listing_and_details():
    fake = FakeWorkday()
    [postings] = _run(fake, _scraper())

    assert len(postings) == 3
    assert all(p.description == "Python role" for p in postings)
    assert len(fake.requests) == 4  # 1 search + 3 details


@pytest.mark.parametrize(
    ("total", "cap", "complete", "searches"),
    [
        (3, 400, True, 1),
        (5, 3, False, 1),  # over the cap
        (5, 400, False, 2),  # page 2 repeats page 1: 6 items, 3 distinct jobs
        (None, 400, False, 1),
        (0, 400, False, 1),  # contradicts the 3 jobs on the page
    ],
)
def test_complete_is_false_when_jobs_are_missing(
    monkeypatch, total, cap, complete, searches
):
    monkeypatch.setattr(workday, "PAGE_SIZE", 3)
    monkeypatch.setattr(workday, "MAX_JOBS_PER_SEARCH", cap)
    fake = FakeWorkday(total=total)
    scraper = _scraper()

    [postings] = _run(fake, scraper)

    assert len(postings) == 3
    assert scraper.complete is complete
    assert sum(r.startswith("POST") for r in fake.requests) == searches


def test_item_without_a_link_makes_the_listing_incomplete(caplog):
    # It can't be saved, so a stored posting for it would look unseen.
    scraper = _scraper()

    with caplog.at_level(logging.WARNING):
        [postings] = _run(FakeWorkday(total=4, pathless=1), scraper)

    assert len(postings) == 3
    assert scraper.complete is False
    assert "read 3 of 4 jobs (1 without a link)" in caplog.text


def test_known_postings_skip_the_detail_request():
    fake = FakeWorkday()
    scraper = _scraper()
    scraper.known_ids = frozenset({"acme_acme-0", "acme_acme-2"})

    [postings] = _run(fake, scraper)

    assert len(postings) == 3
    assert fake.requests == [
        "POST /wday/cxs/acme/careers/jobs",
        "GET /wday/cxs/acme/careers/job/acme-1",
    ]
    # Skipped ones come back without a description and are marked listing-only,
    # so save_postings keeps their stored details.
    assert {p.posting_id: p.description for p in postings} == {
        "acme_acme-0": None,
        "acme_acme-1": "Python role",
        "acme_acme-2": None,
    }
    assert scraper.listing_only_ids == {"acme_acme-0", "acme_acme-2"}


def test_429_on_detail_stops_further_requests_but_keeps_listing():
    fake = FakeWorkday(rate_limit_on={2})  # first detail request

    # The listing is complete, so all 3 postings come back, without details.
    scraper = _scraper()
    [postings] = _run(fake, scraper)

    assert len(postings) == 3
    assert all(p.description is None for p in postings)
    assert scraper.listing_only_ids == {p.posting_id for p in postings}
    # One search, one rate-limited detail, nothing after: no retries.
    assert len(fake.requests) == 2


def test_429_on_search_fails_the_scraper_without_retrying():
    fake = FakeWorkday(rate_limit_on={1})
    [result] = _run(fake, _scraper())

    assert isinstance(result, WorkdayRateLimitedError)
    assert len(fake.requests) == 1


def test_429_stops_every_workday_scraper_in_the_run():
    # The limit is per IP across all Workday companies, so after one 429 the
    # other companies sharing the run's limiter don't even try.
    fake = FakeWorkday(rate_limit_on={1})
    limiter = WorkdayLimiter()
    first, second = _run(fake, _scraper("acme", limiter), _scraper("globex", limiter))

    assert isinstance(first, WorkdayRateLimitedError)
    assert isinstance(second, WorkdayRateLimitedError)
    assert len(fake.requests) == 1


def test_rate_limit_resets_on_the_next_run_on_the_same_loop(tmp_path, monkeypatch):
    # The server runs every scrape on one event loop, so the reset must not
    # depend on a new loop (#23). Each run gets its scrapers from get_scrapers.
    config = tmp_path / "companies.yaml"
    config.write_text(
        "workday:\n"
        "  - https://acme.wd1.myworkdayjobs.com/careers?q=python\n"
        "  - https://globex.wd1.myworkdayjobs.com/careers?q=python\n"
    )
    monkeypatch.setattr(registry, "CONFIG_PATH", config)

    def workday_scrapers():
        scrapers = registry.get_scrapers(Settings(_env_file=None))
        return [s for s in scrapers if isinstance(s, WorkdayScraper)]

    fake = FakeWorkday(rate_limit_on={1})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)) as c:
            runs = []
            for _ in range(2):
                runs.append(
                    await asyncio.gather(
                        *(s.fetch(c) for s in workday_scrapers()),
                        return_exceptions=True,
                    )
                )
            return runs

    first, second = asyncio.run(go())

    assert all(isinstance(r, WorkdayRateLimitedError) for r in first)
    assert [len(r) for r in second] == [3, 3]


# --- storage ----------------------------------------------------------------------


def _posting(**overrides) -> JobPosting:
    fields = {
        "posting_id": "acme_1",
        "source": "workday",
        "company": "acme",
        "title": "Dev",
        "job_url": "https://acme.wd1.myworkdayjobs.com/careers/job/1",
    }
    return JobPosting(**{**fields, **overrides})


def test_upsert_keeps_stored_description_when_new_one_is_missing(conn):
    storage.save_postings(conn, [_posting(description="Original text")])
    storage.save_postings(conn, [_posting(description=None)])

    row = conn.execute("SELECT description FROM postings").fetchone()
    assert row["description"] == "Original text"


def test_upsert_replaces_description_when_a_new_one_arrives(conn):
    storage.save_postings(conn, [_posting(description="Old")])
    storage.save_postings(conn, [_posting(description="New")])

    assert conn.execute("SELECT description FROM postings").fetchone()[0] == "New"


def test_ids_with_description(conn):
    storage.save_postings(
        conn,
        [
            _posting(posting_id="acme_1", description="Has text"),
            _posting(posting_id="acme_2", description=None),
            _posting(posting_id="globex_1", company="globex", description="Has text"),
        ],
    )

    assert storage.ids_with_description(conn, "workday", "acme") == {"acme_1"}
    assert storage.ids_with_description(conn, "workday", None) == {"acme_1", "globex_1"}


def test_listing_only_postings_keep_their_stored_details(conn):
    # #24: a posting skipped through known_ids (or whose detail failed) is
    # built from the listing alone and mustn't overwrite what its detail page gave.
    fake = FakeWorkday(
        detail={
            "jobDescription": "<p>Python and React</p>",
            "location": "US, Remote",
            "remoteType": "Fully Remote",
            "externalUrl": "https://acme.wd1.myworkdayjobs.com/careers/job/acme-0",
        }
    )

    def scrape(known_ids=frozenset()):
        scraper = _scraper()
        scraper.known_ids = known_ids
        [postings] = _run(fake, scraper)
        storage.save_postings(conn, postings, scraper.listing_only_ids)

    def stored():
        return {
            r["posting_id"]: dict(r)
            for r in conn.execute(
                "SELECT posting_id, title, stack, location, remote, workplace_type, "
                "apply_url, description, last_seen, closed_at FROM postings"
            )
        }

    scrape()
    before = stored()
    assert before["acme_acme-0"]["remote"] == 1
    assert json.loads(before["acme_acme-0"]["stack"])  # found Python/React

    conn.execute("UPDATE postings SET closed_at = 'x', last_seen = '2000-01-01'")
    conn.commit()
    scrape(known_ids=frozenset(before))

    after = stored()
    detail_fields = (
        "title",
        "stack",
        "location",
        "remote",
        "workplace_type",
        "apply_url",
        "description",
    )
    for posting_id, row in after.items():
        assert {f: row[f] for f in detail_fields} == {
            f: before[posting_id][f] for f in detail_fields
        }
        assert row["closed_at"] is None
        assert row["last_seen"] > "2000-01-01"


def test_listing_only_posting_is_inserted_when_new(conn):
    # A new posting whose detail request failed is still saved from its listing.
    storage.save_postings(
        conn, [_posting(location="Somewhere")], listing_only={"acme_1"}
    )

    row = conn.execute("SELECT title, location FROM postings").fetchone()
    assert dict(row) == {"title": "Dev", "location": "Somewhere"}


# --- description refresh (#20) ------------------------------------------------------


def _fetched_days_ago(conn, posting_id: str, days: int) -> None:
    when = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    conn.execute(
        "UPDATE postings SET description_fetched_at = ? WHERE posting_id = ?",
        (when, posting_id),
    )
    conn.commit()


def _fetched_at(conn, posting_id: str) -> str | None:
    return conn.execute(
        "SELECT description_fetched_at FROM postings WHERE posting_id = ?",
        (posting_id,),
    ).fetchone()[0]


def test_old_description_is_refetched_and_recent_one_skipped(conn):
    storage.save_postings(
        conn,
        [
            _posting(posting_id="acme_old", description="Text"),
            _posting(posting_id="acme_new", description="Text"),
        ],
    )
    _fetched_days_ago(conn, "acme_old", 31)
    _fetched_days_ago(conn, "acme_new", 29)

    assert storage.ids_with_description(conn, "workday", "acme") == {"acme_new"}


def test_refresh_is_capped_per_run_oldest_first(conn):
    storage.save_postings(
        conn, [_posting(posting_id=f"acme_{i}", description="Text") for i in range(5)]
    )
    for i in range(5):
        _fetched_days_ago(conn, f"acme_{i}", 40 + i)  # acme_4 is the oldest

    known = storage.ids_with_description(conn, "workday", "acme", refresh_limit=2)

    assert known == {"acme_0", "acme_1", "acme_2"}


def test_closed_and_dismissed_postings_are_not_refreshed(conn):
    storage.save_postings(
        conn,
        [
            _posting(posting_id=f"acme_{name}", description="Text")
            for name in ("closed", "dismissed", "open")
        ],
    )
    for name in ("closed", "dismissed", "open"):
        _fetched_days_ago(conn, f"acme_{name}", 60)
    conn.execute("UPDATE postings SET closed_at = 'x' WHERE posting_id = 'acme_closed'")
    conn.execute(
        "UPDATE postings SET dismissed_at = 'x' WHERE posting_id = 'acme_dismissed'"
    )
    conn.commit()

    known = storage.ids_with_description(conn, "workday", "acme", refresh_limit=1)

    assert known == {"acme_closed", "acme_dismissed"}


def test_fetched_at_is_set_with_a_description_and_kept_without_one(conn):
    storage.save_postings(conn, [_posting(posting_id="acme_none", description=None)])
    assert _fetched_at(conn, "acme_none") is None

    storage.save_postings(conn, [_posting(description="Text")])
    _fetched_days_ago(conn, "acme_1", 40)
    old = _fetched_at(conn, "acme_1")

    # A skipped or failed detail fetch arrives without a description.
    storage.save_postings(conn, [_posting(description=None)])
    assert _fetched_at(conn, "acme_1") == old

    storage.save_postings(conn, [_posting(description="Edited")])
    assert _fetched_at(conn, "acme_1") > old


def _age_all(conn, days: int) -> None:
    old = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    conn.execute("UPDATE postings SET last_seen = ?", (old,))
    conn.commit()


def _open_ids(conn) -> set[str]:
    return {
        r[0]
        for r in conn.execute("SELECT posting_id FROM postings WHERE closed_at IS NULL")
    }


def test_close_stale_skips_failed_company_and_source(conn):
    storage.save_postings(
        conn,
        [
            _posting(posting_id="acme_1"),
            _posting(posting_id="globex_1", company="globex"),
            _posting(posting_id="hn_1", source="hackernews", company="Someone"),
            _posting(posting_id="lever_1", source="lever", company="loft"),
        ],
    )
    _age_all(conn, days=40)

    closed = storage.close_stale(
        conn, days=30, skip=[("workday", "acme"), ("hackernews", None)]
    )

    assert closed == 2
    assert _open_ids(conn) == {"acme_1", "hn_1"}


# --- run_scrape wiring ------------------------------------------------------------


class _Scraper(BaseScraper):
    def __init__(self, source, company, postings=None, error=None):
        self.source, self.company = source, company
        self.postings, self.error = postings or [], error
        self.closes_unseen = False

    async def fetch(self, client):
        if self.error:
            raise self.error
        return self.postings


class _KeepOpen:
    """run_scrape closes its connection; keep the test's in-memory one alive."""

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


def test_run_scrape_does_not_close_postings_of_a_failed_scraper(conn, monkeypatch):
    storage.save_postings(
        conn,
        [
            _posting(posting_id="acme_1"),
            _posting(posting_id="lever_1", source="lever", company="loft"),
        ],
    )
    _age_all(conn, days=40)

    known_ids_seen = {}

    class _WorkdayLike(_Scraper):
        wants_known_ids = True

        async def fetch(self, client):
            known_ids_seen["ids"] = self.known_ids
            return await super().fetch(client)

    scrapers = [
        _WorkdayLike("workday", "acme", error=WorkdayRateLimitedError("429")),
        _Scraper("lever", "loft"),  # succeeds, but no longer lists lever_1
    ]
    monkeypatch.setattr(scrape_service, "get_scrapers", lambda settings: scrapers)
    monkeypatch.setattr(storage, "get_connection", lambda: _KeepOpen(conn))

    async def scrape():
        async with httpx.AsyncClient() as http:
            # No Hacker News scraper here, so the LLM is never used.
            return await scrape_service.run_scrape(http, llm=None)

    result = asyncio.run(scrape())

    assert result["scraped"] == {"workday/acme": -1, "lever/loft": 0}
    assert result["closed"] == 1
    assert _open_ids(conn) == {
        "acme_1"
    }  # the failed Workday company's posting stays open
    assert known_ids_seen["ids"] == frozenset()  # acme_1 has no description stored
