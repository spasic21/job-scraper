import sqlite3

import pytest

from job_scraper import migrations
from job_scraper.migrations import MIGRATIONS, get_version, migrate


@pytest.fixture
def raw_conn():
    connection = sqlite3.connect(":memory:")
    yield connection
    connection.close()


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def test_fresh_database_reaches_latest_version(raw_conn):
    migrate(raw_conn)

    assert get_version(raw_conn) == len(MIGRATIONS)
    assert "posted_at" in _columns(raw_conn, "postings")


def test_migrate_is_idempotent(raw_conn):
    migrate(raw_conn)
    migrate(raw_conn)

    assert get_version(raw_conn) == len(MIGRATIONS)
    assert raw_conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 1


def test_failed_migration_rolls_back_its_ddl(raw_conn, monkeypatch):
    def _broken(conn):
        conn.execute("ALTER TABLE postings ADD COLUMN half_done TEXT")
        raise RuntimeError("boom")

    monkeypatch.setattr(migrations, "MIGRATIONS", [*MIGRATIONS, _broken])

    with pytest.raises(RuntimeError, match="boom"):
        migrate(raw_conn)

    # Earlier migrations committed; the broken one left nothing behind
    assert get_version(raw_conn) == len(MIGRATIONS)
    assert "half_done" not in _columns(raw_conn, "postings")


def test_rerun_after_fix_succeeds(raw_conn, monkeypatch):
    attempts = 0

    def _flaky(conn):
        nonlocal attempts
        attempts += 1
        conn.execute("ALTER TABLE postings ADD COLUMN retried TEXT")

        if attempts == 1:
            raise RuntimeError("first try fails")

    monkeypatch.setattr(migrations, "MIGRATIONS", [*MIGRATIONS, _flaky])

    with pytest.raises(RuntimeError):
        migrate(raw_conn)

    # Before the fix this second run failed with "duplicate column name"
    migrate(raw_conn)

    assert get_version(raw_conn) == len(MIGRATIONS) + 1
    assert "retried" in _columns(raw_conn, "postings")


def test_database_newer_than_code_is_rejected(raw_conn):
    migrate(raw_conn)
    raw_conn.execute("UPDATE schema_version SET version = ?", (len(MIGRATIONS) + 1,))
    raw_conn.commit()

    with pytest.raises(RuntimeError, match="older than the database"):
        migrate(raw_conn)


def test_isolation_level_restored(raw_conn):
    before = raw_conn.isolation_level

    migrate(raw_conn)

    assert raw_conn.isolation_level == before


def test_description_fetched_at_is_backfilled_from_first_seen(raw_conn, monkeypatch):
    monkeypatch.setattr(migrations, "MIGRATIONS", MIGRATIONS[:6])
    migrate(raw_conn)
    raw_conn.executemany(
        "INSERT INTO postings (posting_id, source, company, title, job_url, "
        "description, first_seen, last_seen) VALUES (?, 'workday', 'acme', 'Dev', "
        "'https://x', ?, '2026-01-01', '2026-12-01')",
        [("with", "Text"), ("empty", ""), ("none", None)],
    )

    monkeypatch.setattr(migrations, "MIGRATIONS", MIGRATIONS)
    migrate(raw_conn)

    rows = dict(
        raw_conn.execute("SELECT posting_id, description_fetched_at FROM postings")
    )
    assert rows == {"with": "2026-01-01", "empty": None, "none": None}


def test_long_hackernews_compensation_is_cleared(raw_conn, monkeypatch):
    monkeypatch.setattr(migrations, "MIGRATIONS", MIGRATIONS[:8])
    migrate(raw_conn)
    blurb = "Full-Time Distru is transforming into an AI Native ERP. $3.5B in GMV." * 2
    raw_conn.executemany(
        "INSERT INTO postings (posting_id, source, company, title, job_url, "
        "compensation, first_seen, last_seen) VALUES (?, ?, 'acme', 'Dev', "
        "'https://x', ?, '2026-01-01', '2026-12-01')",
        [
            ("blurb", "hackernews", blurb),
            ("salary", "hackernews", "$150k - $200k"),
            ("other", "workday", blurb),
        ],
    )

    monkeypatch.setattr(migrations, "MIGRATIONS", MIGRATIONS)
    migrate(raw_conn)

    rows = dict(raw_conn.execute("SELECT posting_id, compensation FROM postings"))
    assert rows == {"blurb": None, "salary": "$150k - $200k", "other": blurb}
