"""Workable's pagination guards, with a fake API (#17)."""

import asyncio
import logging

import httpx

from job_scraper.scrapers import workable
from job_scraper.scrapers.workable import WorkableScraper


def _job(n: int) -> dict:
    return {"id": f"job-{n}", "title": f"Role {n}", "state": "published"}


def _list(handler) -> tuple[list[dict], int]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    async def run():
        transport = httpx.MockTransport(record)
        async with httpx.AsyncClient(transport=transport) as client:
            return await WorkableScraper("board-id", "acme")._list_jobs(client)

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

    jobs, requests = _list(handler)

    assert [j["id"] for j in jobs] == ["job-1", "job-2"]
    assert requests == 2


def test_stops_when_the_token_is_ignored(caplog):
    # What the live API does with an unknown parameter name: page 1 again.
    def handler(request):
        return httpx.Response(
            200, json={"jobs": [_job(1)], "totalSize": 9, "nextPageToken": "again"}
        )

    with caplog.at_level(logging.WARNING):
        jobs, requests = _list(handler)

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

    with caplog.at_level(logging.WARNING):
        jobs, requests = _list(handler)

    assert (len(jobs), requests) == (3, 3)
    assert "stopped after 3 pages" in caplog.text
