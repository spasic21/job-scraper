"""#10: settings, clients and logging are created at startup, not at import."""

import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient

from job_scraper import storage
from job_scraper.config import Settings, get_settings
from job_scraper.llm.client import LLM
from job_scraper.web.main import create_app


def test_tests_do_not_read_backend_env():
    # conftest turns off the .env file; these are the built-in defaults.
    settings = get_settings()

    assert settings.resume_path == Settings.model_fields["resume_path"].default
    assert settings.peraton_api_key is None


def test_get_settings_is_cached():
    assert get_settings() is get_settings()


def test_importing_the_app_module_reads_no_settings():
    # A fresh interpreter: pytest installs its own log handlers in this one.
    code = (
        "import logging;"
        "from job_scraper.config import get_settings;"
        "import job_scraper.web.main as m;"
        "print(len(logging.getLogger().handlers), get_settings.cache_info().misses,"
        " hasattr(m, 'app'))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert out.stdout.split() == ["0", "0", "False"]


def test_create_app_uses_the_settings_given():
    settings = Settings(_env_file=None, ollama_model="test-model")
    app = create_app(settings)

    assert app.state.settings is settings


def test_create_app_defaults_to_get_settings():
    assert create_app().state.settings is get_settings()


def test_lifespan_creates_and_closes_shared_clients(monkeypatch):
    # Keep startup away from the real database file.
    memory = sqlite3.connect(":memory:", check_same_thread=False)
    monkeypatch.setattr(storage, "adopt_legacy_db", lambda: None)
    monkeypatch.setattr(storage, "get_connection", lambda: memory)

    app = create_app()

    with TestClient(app, base_url="http://localhost"):
        llm, http = app.state.llm, app.state.http
        assert isinstance(llm, LLM)
        assert llm.settings is get_settings()
        assert not http.is_closed

    assert http.is_closed
