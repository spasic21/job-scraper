import logging
import sqlite3
from collections.abc import Callable

# Hackernews story schema
HACKERNEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS stories (
    story_id    INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    points      INTEGER,
    comments    INTEGER,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL    
)
"""

# Job post schema
POSTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS postings (
    posting_id      TEXT NOT NULL,
    source          TEXT NOT NULL,
    company         TEXT NOT NULL,
    title           TEXT NOT NULL,
    description     TEXT,
    compensation    TEXT,
    job_url         TEXT NOT NULL,
    apply_url       TEXT,
    location        TEXT,
    stack           TEXT,
    remote          INTEGER,
    workplace_type  TEXT,
    first_seen      TEXT NOT NULL,
    last_seen       TEXT NOT NULL,
    PRIMARY KEY (source, posting_id)
)
"""

EXTRACTIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS extractions (
    posting_id      TEXT NOT NULL,
    source          TEXT NOT NULL,
    is_job_posting  INTEGER,
    company         TEXT,
    title           TEXT,
    location        TEXT,
    employment      TEXT,
    compensation    TEXT,
    stack           TEXT,
    remote          INTEGER,
    extracted_at    TEXT NOT NULL,
    PRIMARY KEY (source, posting_id)
)
"""

logger = logging.getLogger(__name__)
Migration = Callable[[sqlite3.Connection], None]


def _001_initial(conn: sqlite3.Connection) -> None:
    conn.execute(POSTINGS_SCHEMA)
    conn.execute(EXTRACTIONS_SCHEMA)


def _002_applications(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS applications (
            source      TEXT NOT NULL,
            posting_id  TEXT NOT NULL,
            applied     INTEGER NOT NULL DEFAULT 0,
            applied_at  TEXT,
            status      TEXT,
            notes       TEXT,
            company     TEXT,
            title       TEXT,
            job_url     TEXT,
            PRIMARY KEY (source, posting_id)
        )             
    """)


def _003_digests(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS digests (
            source      TEXT NOT NULL,
            posting_id  TEXT NOT NULL,
            digest      TEXT NOT NULL,
            model       TEXT NOT NULL,
            created_at  TEXT NOT NULL,
            PRIMARY KEY (source, posting_id)
        )
    """)


def _004_posting_visibility(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE postings ADD COLUMN closed_at TEXT")
    conn.execute("ALTER TABLE postings ADD COLUMN dismissed_at TEXT")


def _005_posted_at(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE postings ADD COLUMN posted_at TEXT")


MIGRATIONS: list[Migration] = [
    _001_initial,
    _002_applications,
    _003_digests,
    _004_posting_visibility,
    _005_posted_at,
]


def get_version(conn: sqlite3.Connection) -> int:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER NOT NULL,
            CHECK (version >= 0)
        )""")
    row = conn.execute("SELECT version FROM schema_version").fetchone()

    if row is None:
        conn.execute("""
            INSERT INTO schema_version (version)
            SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM schema_version)
        """)
        conn.commit()

        return 0

    return row[0]


def migrate(conn: sqlite3.Connection) -> None:
    current = get_version(conn)
    pending = MIGRATIONS[current:]

    if not pending:
        return

    for i, migration in enumerate(pending, start=current):
        with conn:
            migration(conn)
            conn.execute("UPDATE schema_version SET version = ?", (i + 1,))

        logger.info("Applied migration %d", i + 1)
