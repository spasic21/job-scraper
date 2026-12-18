import sqlite3

import pytest
from fastapi.testclient import TestClient

from job_scraper.config import Settings, get_settings

# Tests use the defaults (plus any environment variables), never backend/.env.
# Must run before anything calls get_settings(), including importing the app.
Settings.model_config["env_file"] = None
get_settings.cache_clear()

from job_scraper.llm.client import LLM
from job_scraper.migrations import migrate
from job_scraper.models import JobPosting
from job_scraper.web.deps import get_db, get_http, get_llm
from job_scraper.web.main import create_app


class _NoOllama:
    """Stands in for the Ollama client when a test doesn't set its own."""

    async def chat(self, **kwargs):
        raise AssertionError("This test unexpectedly called Ollama")


@pytest.fixture
def conn():
    connection = sqlite3.Connection(":memory:", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    migrate(connection)
    yield connection
    connection.close()


@pytest.fixture
def posting():
    return JobPosting(
        posting_id="test-1",
        source="ashby",
        company="Acme",
        title="Senior Java Engineer",
        job_url="https://example.com/1",
        description="We use Java and Spring Boot.",
        location="Remote (US)",
        remote=True,
        stack=["Java", "Spring Boot"],
    )


@pytest.fixture
def app():
    # A fresh app per test, so overrides and middleware don't leak between tests.
    return create_app(get_settings())


@pytest.fixture
def client(app, conn):
    # lifespan doesn't run under TestClient (no `with`), so provide the clients
    # it would have created.
    app.dependency_overrides[get_db] = lambda: conn
    app.dependency_overrides[get_llm] = lambda: LLM(_NoOllama(), get_settings())
    app.dependency_overrides[get_http] = lambda: None
    # TestClient's default host, "testserver", isn't in allowed_hosts
    return TestClient(app, base_url="http://localhost")
