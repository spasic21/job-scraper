import asyncio
import json

import httpx

from job_scraper.scrapers import workday
from job_scraper.scrapers.workday import (
    WorkdayLimiter,
    WorkdayScraper,
    parse_workday_url,
)

JOBS_PER_SEARCH = 4


class _Tracker:
    def __init__(self):
        self.in_flight = 0
        self.max_in_flight = 0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)

        try:
            await asyncio.sleep(0.01)  # let other requests pile up

            if request.method == "POST":
                search = json.loads(request.content)["searchText"]
                return httpx.Response(
                    200,
                    json={
                        "total": JOBS_PER_SEARCH,
                        "jobPostings": [
                            {"externalPath": f"/job/{search}-{i}", "title": "Developer"}
                            for i in range(JOBS_PER_SEARCH)
                        ],
                    },
                )

            return httpx.Response(
                200, json={"jobPostingInfo": {"jobDescription": "<p>Python</p>"}}
            )
        finally:
            self.in_flight -= 1


def _scraper(tenant: str, limiter: WorkdayLimiter) -> WorkdayScraper:
    config = parse_workday_url(f"https://{tenant}.wd1.myworkdayjobs.com/en-US/careers")
    assert config is not None
    return WorkdayScraper(config, limiter)


async def _run_two_tenants(tracker: _Tracker):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(tracker.handler)
    ) as client:
        limiter = WorkdayLimiter()
        return await asyncio.gather(
            _scraper("acme", limiter).fetch(client),
            _scraper("globex", limiter).fetch(client),
        )


def test_concurrency_limit_is_shared_and_works_across_event_loops(monkeypatch):
    monkeypatch.setattr(workday, "REQUEST_DELAY", 0)

    # Two separate event loops: a limiter is made per run, so it never
    # outlives its loop ("is bound to a different event loop").
    for _ in range(2):
        tracker = _Tracker()
        acme, globex = asyncio.run(_run_two_tenants(tracker))

        expected = len(workday.DEFAULT_SEARCHES) * JOBS_PER_SEARCH
        assert len(acme) == len(globex) == expected
        # Both scrapers together never exceed the shared limit.
        assert tracker.max_in_flight == workday.WORKDAY_CONCURRENCY
