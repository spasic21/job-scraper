import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from job_scraper.llm.client import LLM
from job_scraper.web import main
from job_scraper.web.jobs import ExclusiveJob, JobAlreadyRunningError

# --- ExclusiveJob ---------------------------------------------------------------


def test_second_start_rejected_while_running():
    async def scenario():
        release = asyncio.Event()

        async def job():
            await release.wait()
            return "done"

        exclusive = ExclusiveJob("scrape", job)
        first = exclusive.start()

        with pytest.raises(JobAlreadyRunningError, match="scrape is already running"):
            exclusive.start()

        release.set()
        assert await first == "done"
        assert not exclusive.running

        # Slot is free again once the first run finishes
        second = exclusive.start()
        release.set()
        assert await second == "done"

    asyncio.run(scenario())


def test_failed_job_releases_slot_and_logs(caplog):
    async def scenario():
        async def boom():
            raise RuntimeError("scraper exploded")

        exclusive = ExclusiveJob("scrape", boom)
        task = exclusive.start()

        with pytest.raises(RuntimeError):
            await task

        assert not exclusive.running
        exclusive.start()  # doesn't raise
        await asyncio.sleep(0)

    asyncio.run(scenario())

    assert "scrape failed" in caplog.text


def test_cancel_stops_running_job():
    async def scenario():
        cleaned_up = asyncio.Event()

        async def job():
            try:
                await asyncio.sleep(60)
            finally:
                cleaned_up.set()

        exclusive = ExclusiveJob("scrape", job)
        exclusive.start()
        await asyncio.sleep(0)
        await exclusive.cancel()

        assert cleaned_up.is_set()
        assert not exclusive.running

    asyncio.run(scenario())


def test_cancel_when_idle_is_noop():
    asyncio.run(ExclusiveJob("scrape", lambda: asyncio.sleep(0)).cancel())


def test_client_disconnect_does_not_cancel_job():
    """Mirrors the wait=true path: the request awaits a shielded task."""

    async def scenario():
        release = asyncio.Event()

        async def job():
            await release.wait()
            return "finished"

        exclusive = ExclusiveJob("scrape", job)
        task = exclusive.start()

        async def handler():
            return await asyncio.shield(task)

        request = asyncio.create_task(handler())
        await asyncio.sleep(0)

        request.cancel()  # client went away
        await asyncio.sleep(0)

        assert exclusive.running
        release.set()
        assert await task == "finished"

    asyncio.run(scenario())


# --- /scrape endpoint -----------------------------------------------------------


def test_background_scrape_returns_202(app, client, monkeypatch):
    started: list[tuple] = []
    monkeypatch.setattr(
        main, "scrape_job", SimpleNamespace(start=lambda *args: started.append(args))
    )

    res = client.post("/scrape")

    assert res.status_code == 202
    assert res.json() == {"status": "Scrape started in background."}
    # Started with the app's shared clients (get_http, get_llm) and settings
    [(http, llm, settings)] = started
    assert http is None  # conftest's stand-in for the shared httpx client
    assert isinstance(llm, LLM)
    assert settings is app.state.settings


def test_scrape_while_running_returns_409(client, monkeypatch):
    def busy(*args):
        raise JobAlreadyRunningError(
            "scrape", datetime(2026, 12, 17, 9, 30, tzinfo=UTC)
        )

    monkeypatch.setattr(main, "scrape_job", SimpleNamespace(start=busy))

    res = client.post("/scrape")

    assert res.status_code == 409
    assert res.json()["detail"] == (
        "A scrape is already running (started 2026-12-17T09:30:00+00:00)"
    )


def test_scrape_wait_returns_summary(client, monkeypatch):
    summary = {
        "scraped": {"lever/acme": 3},
        "new_postings": 1,
        "started": "t",
        "closed": 0,
    }

    async def fake_scrape(http, llm, settings):
        return summary

    monkeypatch.setattr(main, "scrape_job", ExclusiveJob("scrape", fake_scrape))

    res = client.post("/scrape?wait=true")

    assert res.status_code == 200
    assert res.json() == summary
