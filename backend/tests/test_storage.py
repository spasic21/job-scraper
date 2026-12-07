from job_scraper import storage


def test_save_and_search(conn, posting):
    storage.save_postings(conn, [posting])

    results = storage.search_postings(conn, title_include=["engineer"])

    assert len(results) == 1
    assert results[0].title == "Senior Java Engineer"


def test_upsert_preserves_first_seen(conn, posting):
    storage.save_postings(conn, [posting])
    first = conn.execute("SELECT first_seen, last_seen FROM postings").fetchone()

    updated = posting.model_copy(update={"title": "Staff Java Engineer"})
    storage.save_postings(conn, [updated])

    second = conn.execute(
        "SELECT first_seen, last_seen, title FROM postings"
    ).fetchone()

    assert second["first_seen"] == first["first_seen"]
    assert second["title"] == "Staff Java Engineer"
    assert conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1


def test_composite_key_allows_same_id_across_sources(conn, posting):
    other = posting.model_copy(update={"source": "greenhouse"})
    storage.save_postings(conn, [posting, other])

    assert conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 2


def test_title_exclude(conn, posting):
    intern = posting.model_copy(
        update={"posting_id": "test-2", "title": "Engineer Intern"}
    )
    storage.save_postings(conn, [posting, intern])

    results = storage.search_postings(
        conn, title_include=["engineer"], title_exclude=["intern"]
    )

    assert len(results) == 1
    assert results[0].posting_id == "test-1"


def test_stack_roundtrips_as_list(conn, posting):
    storage.save_postings(conn, [posting])

    results = storage.search_postings(conn)

    assert results[0].stack == ["Java", "Spring Boot"]
