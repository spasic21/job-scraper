import asyncio

import pytest

from job_scraper import storage


def test_list_postings_omits_description(client, conn, posting):
    storage.save_postings(conn, [posting])

    res = client.get("/postings")

    assert res.status_code == 200
    body = res.json()
    assert len(body) == 1
    assert "description" not in body[0]


def test_get_posting_includes_description(client, conn, posting):
    storage.save_postings(conn, [posting])

    res = client.get("/postings/ashby/test-1")

    assert res.status_code == 200
    assert "Spring Boot" in res.json()["description"]


def test_get_posting_404(client):
    assert client.get("/postings/ashby/nope").status_code == 404


def test_mark_applied(client, conn, posting):
    storage.save_postings(conn, [posting])

    assert client.get("/postings").json()[0]["applied"] is False

    res = client.put("/postings/ashby/test-1/applied", json={"applied": True})
    assert res.status_code == 200
    assert res.json() == {"source": "ashby", "posting_id": "test-1", "applied": True}
    assert client.get("/postings").json()[0]["applied"] is True


def test_mark_applied_takes_a_json_body_not_a_query(client, conn, posting):
    storage.save_postings(conn, [posting])

    res = client.put("/postings/ashby/test-1/applied?applied=true")

    assert res.status_code == 422


def test_mark_applied_404(client):
    res = client.put("/postings/ashby/nope/applied", json={"applied": True})

    assert res.status_code == 404


@pytest.mark.parametrize("action", ["outreach", "digest", "cover-letter"])
def test_posting_without_description_is_422_everywhere(client, conn, posting, action):
    storage.save_postings(conn, [posting.model_copy(update={"description": None})])

    res = client.post(f"/postings/ashby/test-1/{action}")

    assert res.status_code == 422
    assert res.json() == {"detail": "Posting has no description"}


@pytest.mark.parametrize("action", ["outreach", "digest", "cover-letter"])
def test_missing_posting_is_404_everywhere(client, action):
    assert client.post(f"/postings/ashby/nope/{action}").status_code == 404


def test_openapi_documents_scrape_and_applied_responses(client):
    paths = client.get("/openapi.json").json()["paths"]
    ok = "application/json"

    scrape = paths["/scrape"]["post"]["responses"]
    assert scrape["200"]["content"][ok]["schema"] == {
        "$ref": "#/components/schemas/ScrapeSummary"
    }
    assert {r["$ref"] for r in scrape["202"]["content"][ok]["schema"]["anyOf"]} == {
        "#/components/schemas/ScrapeStarted",
        "#/components/schemas/ScrapeSummary",
    }

    applied = paths["/postings/{source}/{posting_id}/applied"]["put"]
    assert applied["responses"]["200"]["content"][ok]["schema"] == {
        "$ref": "#/components/schemas/AppliedState"
    }
    assert "parameters" not in applied or not any(
        p["in"] == "query" for p in applied["parameters"]
    )


def test_async_routes_read_the_database_off_the_event_loop(
    client, conn, posting, monkeypatch
):
    # #9: the LLM routes are async; their storage calls must not block the loop.
    storage.save_postings(conn, [posting.model_copy(update={"description": None})])
    real = storage.get_posting
    loops = []

    def watched(*args):
        try:
            asyncio.get_running_loop()
            loops.append(True)
        except RuntimeError:
            loops.append(False)
        return real(*args)

    monkeypatch.setattr(storage, "get_posting", watched)

    for action in ("outreach", "digest", "cover-letter"):
        assert client.post(f"/postings/ashby/test-1/{action}").status_code == 422

    assert loops == [False, False, False]


def test_list_postings_paging(client, conn, posting):
    storage.save_postings(
        conn,
        [posting.model_copy(update={"posting_id": f"p{i}"}) for i in range(3)],
    )

    assert len(client.get("/postings").json()) == 3  # no limit: everything
    assert len(client.get("/postings?limit=2").json()) == 2
    assert len(client.get("/postings?limit=2&offset=2").json()) == 1


@pytest.mark.parametrize("query", ["limit=0", "limit=1001", "offset=-1"])
def test_list_postings_rejects_bad_paging(client, query):
    assert client.get(f"/postings?{query}").status_code == 422
