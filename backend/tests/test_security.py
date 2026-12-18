import pytest
from fastapi.testclient import TestClient

from job_scraper import storage
from job_scraper.config import Settings
from job_scraper.web.deps import get_db
from job_scraper.web.main import create_app


def test_no_cors_header_for_foreign_origin(client):
    res = client.get("/postings", headers={"Origin": "https://evil.example"})

    assert res.status_code == 200
    assert "access-control-allow-origin" not in res.headers


def test_unknown_host_rejected(app):
    # DNS rebinding: evil.example resolves to 127.0.0.1 but keeps its Host header
    evil = TestClient(app, base_url="http://evil.example")

    assert evil.get("/postings").status_code == 400


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_cross_site_write_blocked(client, conn, posting, site):
    storage.save_postings(conn, [posting])

    res = client.delete("/postings/ashby/test-1", headers={"Sec-Fetch-Site": site})

    assert res.status_code == 403
    assert storage.search_postings(conn)  # still visible, not dismissed


@pytest.mark.parametrize("headers", [{"Sec-Fetch-Site": "same-origin"}, {}])
def test_same_origin_and_non_browser_writes_allowed(client, conn, posting, headers):
    storage.save_postings(conn, [posting])

    res = client.delete("/postings/ashby/test-1", headers=headers)

    assert res.status_code == 204


def test_cross_site_read_allowed(client):
    # Reads are harmless: without CORS headers the browser hides the response
    res = client.get("/postings", headers={"Sec-Fetch-Site": "cross-site"})

    assert res.status_code == 200


def test_allowed_hosts_come_from_the_settings_given(conn):
    app = create_app(Settings(_env_file=None, allowed_hosts=["jobs.internal"]))
    app.dependency_overrides[get_db] = lambda: conn

    assert (
        TestClient(app, base_url="http://jobs.internal").get("/postings").status_code
        == 200
    )
    assert (
        TestClient(app, base_url="http://localhost").get("/postings").status_code == 400
    )


def test_cors_origins_come_from_the_settings_given(conn):
    origin = "http://localhost:5173"
    app = create_app(Settings(_env_file=None, cors_origins=[origin]))
    app.dependency_overrides[get_db] = lambda: conn
    client = TestClient(app, base_url="http://localhost")

    allowed = client.get("/postings", headers={"Origin": origin})
    other = client.get("/postings", headers={"Origin": "https://evil.example"})

    assert allowed.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-origin" not in other.headers


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_cross_site_write_from_a_cors_origin_is_allowed(conn, posting, site):
    # #25: CORS_ORIGINS lets a page on another origin call the API, writes included.
    origin = "http://localhost:5173"
    app = create_app(Settings(_env_file=None, cors_origins=[origin]))
    app.dependency_overrides[get_db] = lambda: conn
    client = TestClient(app, base_url="http://localhost")
    storage.save_postings(conn, [posting])

    def dismiss(from_origin):
        return client.delete(
            "/postings/ashby/test-1",
            headers={"Sec-Fetch-Site": site, "Origin": from_origin},
        )

    blocked = dismiss("https://evil.example")
    assert blocked.status_code == 403
    assert storage.search_postings(conn)  # not dismissed

    allowed = dismiss(origin)
    assert allowed.status_code == 204
    assert allowed.headers["access-control-allow-origin"] == origin


def test_wildcard_cors_origin_does_not_allow_cross_site_writes(conn, posting):
    app = create_app(Settings(_env_file=None, cors_origins=["*"]))
    app.dependency_overrides[get_db] = lambda: conn
    client = TestClient(app, base_url="http://localhost")
    storage.save_postings(conn, [posting])

    res = client.delete(
        "/postings/ashby/test-1",
        headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
    )

    assert res.status_code == 403
