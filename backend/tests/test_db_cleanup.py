import sqlite3

import pytest

from job_scraper import storage
from job_scraper.migrations import MIGRATIONS, _006_drop_stories, migrate


def _make_db(path, rows=("a", "b")):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.executemany("INSERT INTO t VALUES (?)", [(r,) for r in rows])
    conn.commit()
    return conn


def _rows(path):
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT x FROM t ORDER BY x")]
    finally:
        conn.close()


# --- stories.db -> jobs.db ------------------------------------------------------


def test_renames_legacy_db_and_keeps_data(tmp_path):
    legacy, new = tmp_path / "stories.db", tmp_path / "jobs.db"
    _make_db(legacy).close()

    storage.adopt_legacy_db(new, legacy)

    assert not legacy.exists()
    assert not (tmp_path / "stories.db-wal").exists()
    assert _rows(new) == ["a", "b"]


def test_refuses_when_legacy_db_is_open(tmp_path):
    legacy, new = tmp_path / "stories.db", tmp_path / "jobs.db"
    other_program = _make_db(legacy)

    try:
        with pytest.raises(RuntimeError, match="another program"):
            storage.adopt_legacy_db(new, legacy)

        assert legacy.exists()
        assert not new.exists()
    finally:
        other_program.close()

    assert _rows(legacy) == ["a", "b"]


def test_prefers_new_db_when_both_exist(tmp_path):
    legacy, new = tmp_path / "stories.db", tmp_path / "jobs.db"
    _make_db(legacy, rows=("old",)).close()
    _make_db(new, rows=("new",)).close()

    storage.adopt_legacy_db(new, legacy)

    assert _rows(new) == ["new"]
    assert _rows(legacy) == ["old"]  # left alone


def test_no_legacy_db_is_a_no_op(tmp_path):
    storage.adopt_legacy_db(tmp_path / "jobs.db", tmp_path / "stories.db")

    assert list(tmp_path.iterdir()) == []


# --- leftover stories table -----------------------------------------------------


def _stories_table(conn, rows=0):
    conn.execute("CREATE TABLE stories (story_id INTEGER PRIMARY KEY, title TEXT)")
    conn.executemany(
        "INSERT INTO stories (title) VALUES (?)", [("x",) for _ in range(rows)]
    )


def _has_stories(conn):
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'stories'"
        ).fetchone()
        is not None
    )


def test_migration_drops_empty_stories_table():
    conn = sqlite3.connect(":memory:")
    _stories_table(conn)

    _006_drop_stories(conn)

    assert not _has_stories(conn)


def test_migration_keeps_stories_table_with_rows():
    conn = sqlite3.connect(":memory:")
    _stories_table(conn, rows=2)

    _006_drop_stories(conn)

    assert _has_stories(conn)


def test_full_migration_on_db_with_leftover_stories_table():
    conn = sqlite3.connect(":memory:")
    _stories_table(conn)

    migrate(conn)

    assert not _has_stories(conn)
    assert _006_drop_stories in MIGRATIONS


# --- removed debug endpoint -------------------------------------------------------


def test_slow_endpoint_is_gone(client):
    assert client.get("/slow").status_code == 404
