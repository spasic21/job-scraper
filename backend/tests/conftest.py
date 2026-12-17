import sqlite3

import pytest
from fastapi.testclient import TestClient

from job_scraper.migrations import migrate
from job_scraper.models import JobPosting
from job_scraper.web.deps import get_db
from job_scraper.web.main import app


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
def client(conn):
    app.dependency_overrides[get_db] = lambda: conn
    # TestClient's default host, "testserver", isn't in allowed_hosts
    yield TestClient(app, base_url="http://localhost")
    app.dependency_overrides.clear()
