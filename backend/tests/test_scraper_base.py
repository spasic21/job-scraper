import asyncio

import httpx
import pytest

from job_scraper.config import Settings
from job_scraper.scrapers import registry
from job_scraper.scrapers.base import BaseScraper, Scraper, get_json, request_with_retry
from job_scraper.scrapers.registry import get_scrapers

# --- request_with_retry / get_json ------------------------------------------------


def _run(statuses: list, **kwargs):
    """Answer with `statuses` in order (an exception instance is raised instead).
    Returns (result or exception, number of requests made)."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        status = statuses[len(calls) - 1]
        if isinstance(status, Exception):
            raise status
        return httpx.Response(status, json={"ok": len(calls)})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            try:
                return await get_json(
                    c, "https://example.com/x", min_wait=0, max_wait=0, **kwargs
                )
            except Exception as e:  # noqa: BLE001 - returned for the assertions
                return e

    return asyncio.run(go()), len(calls)


def test_get_json_returns_parsed_body():
    assert _run([200]) == ({"ok": 1}, 1)


@pytest.mark.parametrize("first", [503, 429, httpx.ConnectError("down")])
def test_retries_transient_errors(first):
    assert _run([first, 200]) == ({"ok": 2}, 2)


def test_client_errors_are_not_retried():
    result, calls = _run([404, 200])

    assert isinstance(result, httpx.HTTPStatusError)
    assert result.response.status_code == 404
    assert calls == 1


def test_gives_up_after_attempts():
    result, calls = _run([503, 503, 503, 200], attempts=3)

    assert isinstance(result, httpx.HTTPStatusError)
    assert calls == 3


def test_request_with_retry_passes_method_and_body():
    seen = []

    def handler(request):
        seen.append((request.method, request.content))
        return httpx.Response(200)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await request_with_retry(
                c, "POST", "https://example.com", json={"a": 1}
            )

    assert asyncio.run(go()).status_code == 200
    assert seen == [("POST", b'{"a":1}')]


# --- the Scraper protocol --------------------------------------------------------


def test_base_scraper_defaults():
    class Board(BaseScraper):
        source = "board"

    s = Board()
    assert (s.company, s.closes_unseen, s.wants_known_ids) == (None, True, False)
    assert s.known_ids == frozenset()
    assert s.complete is True
    assert s.merges_copies is False
    assert s.label == "board"

    s.company = "acme"
    assert s.label == "board/acme"


@pytest.fixture
def scrapers():
    return get_scrapers(Settings(_env_file=None, peraton_api_key="test-key"))


def test_every_configured_scraper_satisfies_the_protocol(scrapers):
    assert scrapers
    for s in scrapers:
        assert isinstance(s, Scraper), s


def test_labels_are_unchanged(scrapers):
    # run_scrape reports results by label, so these must not drift.
    by_source = {}
    for s in scrapers:
        by_source.setdefault(s.source, s.label)

    assert by_source["ashby"] == "ashby/notion"
    assert by_source["greenhouse"] == "greenhouse/stripe"
    assert by_source["lever"] == "lever/loftorbital"
    assert by_source["hackernews"] == "hackernews"
    assert by_source["remoteok"] == "remoteok"
    assert by_source["dice"] == "dice"
    assert by_source["peraton"] == "peraton/peraton"
    assert by_source["workable"] == "workable/ottimate"
    assert by_source["workday"] == "workday/nvidia"


def test_no_two_scrapers_share_a_source_and_company(scrapers):
    keys = [(s.source, s.company) for s in scrapers]
    assert len(keys) == len(set(keys))


def test_duplicate_entries_are_rejected(tmp_path, monkeypatch):
    config = tmp_path / "companies.yaml"
    config.write_text(
        """
workable:
  - id: abc
    company: tiger-analytics
    filters:
      departments: [Data Science]
  - id: abc
    company: tiger-analytics
    filters:
      departments: [Data Science, MLE]
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CONFIG_PATH", config)

    with pytest.raises(ValueError, match="workable/tiger-analytics"):
        get_scrapers(Settings(_env_file=None))


def test_closing_and_known_ids_flags(scrapers):
    flags = {s.source: (s.closes_unseen, s.wants_known_ids) for s in scrapers}

    # Sources whose runs don't see every open posting mustn't close the rest.
    assert flags["remoteok"] == (False, False)
    assert flags["dice"] == (False, False)
    assert flags["workday"] == (True, True)
    assert flags["ashby"] == (True, False)
