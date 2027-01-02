import pytest
from factories import make_extraction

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


def test_count_new_since(conn, posting):
    before = storage.now()
    storage.save_postings(conn, [posting])
    after = storage.now()

    assert storage.count_new_since(conn, before) == 1
    assert storage.count_new_since(conn, after) == 0


def test_scrape_queries_use_the_indexes(conn):
    # #13: these filter on last_seen / first_seen and shouldn't scan the table.
    queries = [
        (
            "UPDATE postings SET closed_at = 'x' WHERE closed_at IS NULL AND last_seen < ?",
            ["t"],
        ),
        ("SELECT COUNT(*) FROM postings WHERE first_seen > ?", ["t"]),
    ]

    for sql, params in queries:
        plan = " ".join(
            r[-1] for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}", params)
        )
        assert "USING" in plan and "INDEX" in plan, (sql, plan)


def test_fill_compensation_only_when_missing(conn, posting):
    storage.save_postings(
        conn,
        [
            posting,
            posting.model_copy(update={"posting_id": "paid", "compensation": "$200k"}),
        ],
    )

    storage.fill_compensation(conn, "ashby", "test-1", "$150k")
    storage.fill_compensation(conn, "ashby", "paid", "$1")

    rows = dict(conn.execute("SELECT posting_id, compensation FROM postings"))
    assert rows == {"test-1": "$150k", "paid": "$200k"}


# --- search: paging and literal terms (#12) -----------------------------------------


def _titled(posting, *titles):
    return [
        posting.model_copy(update={"posting_id": f"p{i}", "title": t})
        for i, t in enumerate(titles)
    ]


def _titles(cards):
    return [c.title for c in cards]


def test_search_pages_do_not_overlap(conn, posting):
    storage.save_postings(conn, _titled(posting, *(f"Engineer {i}" for i in range(5))))

    pages = [storage.search_postings(conn, limit=2, offset=o) for o in (0, 2, 4)]

    assert [len(p) for p in pages] == [2, 2, 1]
    assert [t for page in pages for t in _titles(page)] == _titles(
        storage.search_postings(conn)
    )


def test_search_offset_without_limit(conn, posting):
    storage.save_postings(conn, _titled(posting, "A", "B", "C"))

    assert _titles(storage.search_postings(conn, offset=1)) == ["B", "C"]


def test_search_is_case_insensitive(conn, posting):
    storage.save_postings(conn, _titled(posting, "Senior JAVA Engineer"))

    assert storage.search_postings(conn, title_include=["java"])
    assert not storage.search_postings(conn, title_exclude=["Java"])


@pytest.mark.parametrize(
    ("term", "expected"),
    [
        ("100%", ["100% Remote"]),  # % is literal, not "anything"
        ("C_", ["C_ Developer"]),  # _ is literal, not "any one character"
        ("a\\b", ["a\\b Tools"]),  # backslash is literal too
    ],
)
def test_search_terms_match_literally(conn, posting, term, expected):
    storage.save_postings(
        conn,
        _titled(
            posting,
            "100% Remote",
            "1000 Remote",
            "C_ Developer",
            "CX Developer",
            "a\\b Tools",
        ),
    )

    assert _titles(storage.search_postings(conn, title_include=[term])) == expected


def test_description_search_matches_literally(conn, posting):
    storage.save_postings(
        conn,
        [
            posting.model_copy(
                update={"posting_id": "a", "description": "Equity: 0.5%"}
            ),
            posting.model_copy(
                update={"posting_id": "b", "description": "Equity: 0.55"}
            ),
        ],
    )

    found = storage.search_postings(conn, description_include=["0.5%"])

    assert [c.posting_id for c in found] == ["a"]


def test_extraction_with_null_is_job_posting_loads_as_not_a_job(conn):
    storage.save_extractions(conn, "hackernews", {"1": make_extraction()})
    conn.execute("UPDATE extractions SET is_job_posting = NULL")

    loaded = storage.get_extractions(conn, "hackernews", ["1"])

    assert loaded["1"].is_job_posting is False


def test_match_open_copies(conn, posting):
    def make(posting_id, **fields):
        return posting.model_copy(update={"posting_id": posting_id, **fields})

    def match(*postings):
        return storage.match_open_copies(conn, "ashby", "Acme", list(postings))

    storage.save_postings(
        conn,
        [
            make("a"),
            make("empty", title="Empty", description=None),
            make("other", title="Other", company="Globex"),
            make("closed", title="Closed"),
        ],
    )
    conn.execute("UPDATE postings SET closed_at = 'x' WHERE posting_id = 'closed'")

    assert match(make("b")) == {"b": "a"}
    # A stored posting is matched once, and not if this run returned it.
    assert match(make("b"), make("c")) == {"b": "a"}
    assert match(make("a"), make("b")) == {}

    assert match(make("b", description="Edited")) == {}
    assert match(make("b", title="Empty", description=None)) == {}
    assert match(make("b", title="Other")) == {}
    assert match(make("b", title="Closed")) == {}

    # Already open under its own id.
    storage.save_postings(conn, [make("b")])
    assert match(make("b")) == {}
