import logging
import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager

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


def _006_drop_stories(conn: sqlite3.Connection) -> None:
    # Leftover table from an earlier project; nothing reads or writes it. Only
    # dropped when empty, so a database that somehow has rows there keeps them.
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'stories'"
    ).fetchone()

    if exists and conn.execute("SELECT COUNT(*) FROM stories").fetchone()[0] == 0:
        conn.execute("DROP TABLE stories")


def _007_description_fetched_at(conn: sqlite3.Connection) -> None:
    # When the stored description was last fetched, so stale ones can be
    # refreshed (#20). Existing descriptions get first_seen: the oldest they can
    # be. The per-run refresh cap spreads the resulting backlog over many runs.
    conn.execute("ALTER TABLE postings ADD COLUMN description_fetched_at TEXT")
    conn.execute("""
        UPDATE postings SET description_fetched_at = first_seen
        WHERE description IS NOT NULL AND description != ''
    """)


def _008_posting_indexes(conn: sqlite3.Connection) -> None:
    # Every scrape filters on these: close_unseen/close_stale on last_seen and
    # closed_at, the new-postings count on first_seen.
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_postings_last_seen ON postings(last_seen)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_postings_closed_at ON postings(closed_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_postings_first_seen ON postings(first_seen)"
    )


def _009_clear_hackernews_blurb_compensation(conn: sqlite3.Connection) -> None:
    # The Hacker News header parser used to take any segment containing a
    # currency sign as the salary, so company blurbs ("$3.5B in annual GMV...")
    # were stored as compensation. The upsert keeps a stored value when a new
    # scrape sends NULL, so the fixed parser can't clear them on its own. 80 is
    # the parser's MAX_SEGMENT_CHARS, copied so this migration never changes.
    conn.execute("""
        UPDATE postings SET compensation = NULL
        WHERE source = 'hackernews' AND length(compensation) > 80
    """)


MIGRATIONS: list[Migration] = [
    _001_initial,
    _002_applications,
    _003_digests,
    _004_posting_visibility,
    _005_posted_at,
    _006_drop_stories,
    _007_description_fetched_at,
    _008_posting_indexes,
    _009_clear_hackernews_blurb_compensation,
]


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Generator[None]:
    """Run a block in one explicit transaction, DDL included.

    Python's sqlite3 only opens implicit transactions before INSERT/UPDATE/DELETE,
    so `with conn:` leaves CREATE and ALTER in autocommit mode. If a migration
    failed halfway, its earlier statements stayed committed. Turning off implicit
    transactions and issuing BEGIN ourselves makes the whole block atomic.
    IMMEDIATE takes the write lock up front, so two processes starting together
    (e.g. the dev reloader) can't both apply the same migration.
    """
    conn.commit()  # flush any implicit transaction before switching modes
    previous = conn.isolation_level
    conn.isolation_level = None

    try:
        conn.execute("BEGIN IMMEDIATE")

        try:
            yield
        except BaseException:
            conn.execute("ROLLBACK")
            raise

        conn.execute("COMMIT")
    finally:
        conn.isolation_level = previous


def _read_version(conn: sqlite3.Connection) -> int:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER NOT NULL,
            CHECK (version >= 0)
        )""")
    row = conn.execute("SELECT version FROM schema_version").fetchone()

    if row is None:
        conn.execute("INSERT INTO schema_version (version) VALUES (0)")

        return 0

    return row[0]


def get_version(conn: sqlite3.Connection) -> int:
    with _transaction(conn):
        return _read_version(conn)


def migrate(conn: sqlite3.Connection) -> None:
    latest = len(MIGRATIONS)

    while True:
        # One transaction per migration. The version is re-read inside it, so a
        # migration another process applied in the meantime is not run twice.
        with _transaction(conn):
            current = _read_version(conn)

            if current > latest:
                raise RuntimeError(
                    f"Database schema is version {current}, but this code only knows "
                    f"{latest} migrations. Is the code older than the database?"
                )

            if current == latest:
                return

            MIGRATIONS[current](conn)
            conn.execute("UPDATE schema_version SET version = ?", (current + 1,))

        logger.info("Applied migration %d", current + 1)
