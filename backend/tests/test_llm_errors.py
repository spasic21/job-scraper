import asyncio
from types import SimpleNamespace

import httpx
import pytest
from factories import make_extraction
from ollama import ResponseError
from tenacity import wait_none

from job_scraper import storage
from job_scraper.config import get_settings
from job_scraper.llm import extraction
from job_scraper.llm.client import (
    LLM,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    complete,
)
from job_scraper.models import ExtractedPosting, JobDigest
from job_scraper.web import main


class FakeOllama:
    """Stands in for ollama.AsyncClient: raises `error` or returns `content`."""

    def __init__(self, error: BaseException | None = None, content: str = ""):
        self.error = error
        self.content = content

    async def chat(self, **kwargs):
        if self.error:
            raise self.error

        return SimpleNamespace(message=SimpleNamespace(content=self.content))


def _llm(fake=None) -> LLM:
    return LLM(fake or FakeOllama(), get_settings())


def _complete_with(monkeypatch, fake: FakeOllama):
    return asyncio.run(complete(_llm(fake), "system", "user", ExtractedPosting))


# --- complete(): each failure becomes the right LLMError -----------------------


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # What the ollama client raises for httpx.ConnectError
        (ConnectionError("Failed to connect to Ollama"), LLMUnavailableError),
        (httpx.RemoteProtocolError("connection dropped"), LLMUnavailableError),
        (httpx.ReadError("reset by peer"), LLMUnavailableError),
        (httpx.ReadTimeout("slow model"), LLMTimeoutError),
        # A subclass of TransportError too; must still count as a timeout
        (httpx.ConnectTimeout("no answer"), LLMTimeoutError),
        (ResponseError('{"error": "model not found"}', 404), LLMResponseError),
    ],
)
def test_complete_maps_errors(monkeypatch, error, expected):
    with pytest.raises(expected):
        _complete_with(monkeypatch, FakeOllama(error=error))


def test_complete_includes_ollama_reason(monkeypatch):
    error = ResponseError('{"error": "model \'qwen3:14b\' not found"}', 404)

    with pytest.raises(LLMResponseError, match="qwen3:14b' not found"):
        _complete_with(monkeypatch, FakeOllama(error=error))


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not json",
        make_extraction().model_dump_json().replace("[]", '"not a list"'),
        # Skipped fields must fail, not be filled in with defaults
        '{"company": "Acme", "stack": ["Python"]}',
    ],
)
def test_complete_rejects_bad_output(monkeypatch, content):
    with pytest.raises(LLMResponseError):
        _complete_with(monkeypatch, FakeOllama(content=content))


def test_complete_returns_parsed_model(monkeypatch):
    expected = make_extraction(company="Acme", stack=["Python"])

    result = _complete_with(monkeypatch, FakeOllama(content=expected.model_dump_json()))

    assert result == expected


# --- API: errors become 503 / 504 / 502 with a useful message ----------------


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (LLMUnavailableError("Can't reach Ollama"), 503),
        (LLMTimeoutError("Ollama timed out"), 504),
        (LLMResponseError("bad output"), 502),
    ],
)
def test_digest_endpoint_status(client, conn, posting, monkeypatch, error, status):
    async def failing(llm, description):
        raise error

    monkeypatch.setattr(main, "generate_digest", failing)
    storage.save_postings(conn, [posting])

    res = client.post("/postings/ashby/test-1/digest")

    assert res.status_code == status
    assert res.json()["detail"] == str(error)
    assert storage.get_digest(conn, "ashby", "test-1") is None


@pytest.mark.parametrize("path", ["outreach", "cover-letter"])
def test_generation_endpoints_report_ollama_down(
    client, conn, posting, monkeypatch, path
):
    async def failing(*args, **kwargs):
        raise LLMUnavailableError("Can't reach Ollama")

    monkeypatch.setattr(main, "generate_outreach", failing)
    monkeypatch.setattr(main, "generate_cover_letter", failing)
    storage.save_postings(conn, [posting])

    assert client.post(f"/postings/ashby/test-1/{path}").status_code == 503


def test_digest_endpoint_success_still_saves(client, conn, posting, monkeypatch):
    digest = JobDigest(
        summary="Build APIs.",
        responsibilities=[],
        required=[],
        nice_to_have=[],
        compensation=None,
        work_arrangement=None,
        eligibility=None,
    )

    async def ok(llm, description):
        return digest

    monkeypatch.setattr(main, "generate_digest", ok)
    storage.save_postings(conn, [posting])

    assert client.post("/postings/ashby/test-1/digest").status_code == 200
    assert storage.get_digest(conn, "ashby", "test-1") == digest


# --- extract_batch: stops early when Ollama is down, skips bad postings ---------


def test_batch_stops_after_ollama_is_down(monkeypatch):
    calls: list[str] = []

    async def down(llm, text):
        calls.append(text)
        raise LLMUnavailableError("down")

    monkeypatch.setattr(extraction, "extract_one", down)
    texts = {str(i): f"posting {i}" for i in range(10)}

    out = asyncio.run(
        extraction.extract_batch(_llm(), texts, on_result=None, concurrency=1)
    )

    assert out == {}
    assert len(calls) == 1  # the other 9 never hit Ollama


def test_batch_skips_bad_output_and_continues(monkeypatch):
    saved: list[str] = []

    async def flaky(llm, text):
        if text == "bad":
            raise LLMResponseError("bad output")

        return make_extraction(company=text)

    monkeypatch.setattr(extraction, "extract_one", flaky)

    async def save(pid, _):
        saved.append(pid)

    out = asyncio.run(
        extraction.extract_batch(
            _llm(), {"1": "Acme", "2": "bad", "3": "Globex"}, on_result=save
        )
    )

    assert set(out) == {"1", "3"}
    assert sorted(saved) == ["1", "3"]


# --- extract_one retry policy ---------------------------------------------------


def _count_complete_calls(monkeypatch, errors: list[BaseException]) -> list[int]:
    calls = [0]

    async def fake_complete(*args, **kwargs):
        calls[0] += 1

        if errors:
            raise errors.pop(0)

        return make_extraction(company="Acme")

    monkeypatch.setattr(extraction, "complete", fake_complete)

    return calls


def test_extract_one_retries_while_unreachable(monkeypatch):
    calls = _count_complete_calls(
        monkeypatch, [LLMUnavailableError("starting"), LLMUnavailableError("starting")]
    )
    fast = extraction.extract_one.retry_with(wait=wait_none())

    assert asyncio.run(fast(_llm(), "text")).company == "Acme"
    assert calls[0] == 3


@pytest.mark.parametrize("error", [LLMTimeoutError("slow"), LLMResponseError("bad")])
def test_extract_one_does_not_retry_other_errors(monkeypatch, error):
    calls = _count_complete_calls(monkeypatch, [error])
    fast = extraction.extract_one.retry_with(wait=wait_none())

    with pytest.raises(type(error)):
        asyncio.run(fast(_llm(), "text"))

    assert calls[0] == 1
