import pytest
from fastapi.testclient import TestClient

from job_scraper import storage
from job_scraper.web.main import app


def test_no_cors_header_for_foreign_origin(client):
    res = client.get("/postings", headers={"Origin": "https://evil.example"})

    assert res.status_code == 200
    assert "access-control-allow-origin" not in res.headers


def test_unknown_host_rejected(conn):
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
