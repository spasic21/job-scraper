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

    res = client.put("/postings/ashby/test-1/applied?applied=true")
    assert res.status_code == 200
    assert client.get("/postings").json()[0]["applied"] is True
