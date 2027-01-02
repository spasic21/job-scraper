"""Workable's pagination guards, with a fake API (#17)."""

import asyncio
import logging

import httpx

from job_scraper.scrapers import workable
from job_scraper.scrapers.workable import WorkableScraper


def _scraper() -> WorkableScraper:
    return WorkableScraper("board-id", "acme")


def _job(n: int) -> dict:
    return {"id": f"job-{n}", "title": f"Role {n}", "state": "published"}


def _list(handler, scraper: WorkableScraper | None = None) -> tuple[list[dict], int]:
    scraper = scraper or _scraper()
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    async def run():
        transport = httpx.MockTransport(record)
        async with httpx.AsyncClient(transport=transport) as client:
            return await scraper._list_jobs(client)

    return asyncio.run(run()), len(requests)


def test_sends_the_token_back_as_page_token():
    def handler(request):
        token = request.url.params.get("pageToken")
        if token is None:
            return httpx.Response(
                200, json={"jobs": [_job(1)], "totalSize": 2, "nextPageToken": "t2"}
            )
        assert token == "t2"
        return httpx.Response(200, json={"jobs": [_job(2)], "totalSize": 2})

    scraper = _scraper()
    jobs, requests = _list(handler, scraper)

    assert [j["id"] for j in jobs] == ["job-1", "job-2"]
    assert requests == 2
    assert scraper.complete is True


def test_stops_when_the_token_is_ignored(caplog):
    # What the live API does with an unknown parameter name: page 1 again.
    def handler(request):
        return httpx.Response(
            200, json={"jobs": [_job(1)], "totalSize": 9, "nextPageToken": "again"}
        )

    scraper = _scraper()

    with caplog.at_level(logging.WARNING):
        jobs, requests = _list(handler, scraper)

    assert scraper.complete is False
    assert len(jobs) == 1
    assert requests == 2
    assert "repeated earlier jobs" in caplog.text
    assert "got 1 of 9 jobs" in caplog.text


def test_stops_at_the_page_cap(monkeypatch, caplog):
    monkeypatch.setattr(workable, "MAX_PAGES", 3)
    count = iter(range(100))

    def handler(request):
        n = next(count)
        return httpx.Response(
            200, json={"jobs": [_job(n)], "totalSize": 100, "nextPageToken": f"t{n}"}
        )

    scraper = _scraper()

    with caplog.at_level(logging.WARNING):
        jobs, requests = _list(handler, scraper)

    assert scraper.complete is False
    assert (len(jobs), requests) == (3, 3)
    assert "stopped after 3 pages" in caplog.text


def test_early_stop_without_a_total_is_incomplete():
    def handler(request):
        return httpx.Response(200, json={"jobs": [_job(1)], "nextPageToken": "again"})

    scraper = _scraper()
    _list(handler, scraper)

    assert scraper.complete is False


def test_trailing_empty_page_is_complete():
    def handler(request):
        jobs = [] if request.url.params.get("pageToken") else [_job(1)]
        return httpx.Response(
            200, json={"jobs": jobs, "totalSize": 1, "nextPageToken": "t2"}
        )

    scraper = _scraper()
    _list(handler, scraper)

    assert scraper.complete is True


def test_duplicate_on_one_page_does_not_hide_a_missing_job():
    def handler(request):
        return httpx.Response(
            200, json={"jobs": [_job(1), _job(1), _job(2)], "totalSize": 3}
        )

    scraper = _scraper()
    jobs, _ = _list(handler, scraper)

    assert [j["id"] for j in jobs] == ["job-1", "job-2"]
    assert scraper.complete is False
