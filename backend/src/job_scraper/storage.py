import json
import logging
import sqlite3
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from job_scraper.models import ExtractedPosting, JobDigest, JobPosting, JobPostingCard

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
DB_PATH = BACKEND_DIR / "jobs.db"
# The database's name before it was renamed; adopt_legacy_db() moves it.
LEGACY_DB_PATH = BACKEND_DIR / "stories.db"


POSTINGS_UPSERT = """
INSERT INTO postings (
    posting_id, source, company, title, job_url, apply_url,
    description, compensation, location, stack, remote, workplace_type,
    posted_at, description_fetched_at, first_seen, last_seen
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(source, posting_id) DO UPDATE SET
    company         = excluded.company,
    title           = excluded.title,
    job_url         = excluded.job_url,
    apply_url       = excluded.apply_url,
    -- A failed detail fetch arrives as NULL; keep the stored description.
    description     = COALESCE(excluded.description, postings.description),
    description_fetched_at = COALESCE(
        excluded.description_fetched_at, postings.description_fetched_at
    ),
    compensation    = COALESCE(excluded.compensation, postings.compensation),
    location        = excluded.location,
    stack           = excluded.stack,
    remote          = excluded.remote,
    workplace_type  = excluded.workplace_type,
    posted_at       = COALESCE(excluded.posted_at, postings.posted_at),
    last_seen       = excluded.last_seen,
    closed_at       = NULL
"""

# For postings built from a listing alone. A new one is inserted as is; a stored
# one keeps its details and is only marked seen (and reopened).
POSTINGS_SEEN_UPSERT = """
INSERT INTO postings (
    posting_id, source, company, title, job_url, apply_url,
    description, compensation, location, stack, remote, workplace_type,
    posted_at, description_fetched_at, first_seen, last_seen
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(source, posting_id) DO UPDATE SET
    title           = excluded.title,
    last_seen       = excluded.last_seen,
    closed_at       = NULL
"""

EXTRACTIONS_UPSERT = """
INSERT INTO extractions (
    posting_id, source, is_job_posting, company, title, location, employment, compensation, stack, remote, extracted_at
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(source, posting_id) DO UPDATE SET
    is_job_posting  = excluded.is_job_posting,
    company         = excluded.company,
    title           = excluded.title,
    location        = excluded.location,
    employment      = excluded.employment,
    compensation    = excluded.compensation,
    stack           = excluded.stack,
    remote          = excluded.remote,
    extracted_at    = excluded.extracted_at
"""

APPLICATION_UPSERT = """
INSERT INTO applications (
    source, posting_id, applied, applied_at, company, title, job_url
)
VALUES (?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(source, posting_id) DO UPDATE SET
    applied     = excluded.applied,
    applied_at  = excluded.applied_at
"""


LIKE = "LIKE ? ESCAPE '\\'"


def _contains(term: str) -> str:
    """A LIKE pattern matching `term` anywhere, with its own % and _ literal."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    return f"%{escaped}%"


def _parse_row[T: BaseModel](model: type[T], row: sqlite3.Row) -> T:
    data = dict(row)
    data["stack"] = json.loads(data.get("stack") or "[]")

    return model(**data)


def search_postings(
    conn: sqlite3.Connection,
    title_include: list[str] | None = None,
    title_exclude: list[str] | None = None,
    description_include: list[str] | None = None,
    remote_only: bool = False,
    source: str | None = None,
    since: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[JobPostingCard]:
    """Search open (or applied) postings. Terms are substrings, matched
    case-insensitively (SQLite's LIKE ignores ASCII case) and literally: `%` and
    `_` in a term are not wildcards. Without `limit`, returns every match."""
    clauses: list[str] = []
    clauses.append(
        "((p.closed_at IS NULL AND p.dismissed_at IS NULL) OR COALESCE(a.applied, 0) = 1)"
    )

    params: list = []

    if title_include:
        ors = " OR ".join(f"p.title {LIKE}" for _ in title_include)
        clauses.append(f"({ors})")
        params.extend(_contains(t) for t in title_include)

    if title_exclude:
        for term in title_exclude:
            clauses.append(f"p.title NOT {LIKE}")
            params.append(_contains(term))

    if description_include:
        ors = " OR ".join(f"p.description {LIKE}" for _ in description_include)
        clauses.append(f"({ors})")
        params.extend(_contains(d) for d in description_include)

    if remote_only:
        clauses.append("p.remote = 1")

    if source:
        clauses.append("p.source = ?")
        params.append(source)

    if since:
        clauses.append("p.first_seen > ?")
        params.append(since)

    where = f"WHERE {' AND '.join(clauses)}"

    sql = f"""
        SELECT p.posting_id, p.source, p.company, p.title, p.job_url, 
                p.compensation, p.location, p.stack, p.remote, p.first_seen, p.posted_at,
                COALESCE(a.applied, 0) AS applied, a.applied_at
        FROM postings p
        LEFT JOIN applications a
            ON a.source = p.source AND a.posting_id = p.posting_id
        {where}
        ORDER BY p.company, p.title, p.source, p.posting_id
    """

    # The order ends on the primary key, so pages never overlap or skip rows.
    if limit is not None or offset:
        sql += " LIMIT ? OFFSET ?"
        params.extend([-1 if limit is None else limit, offset])

    cursor = conn.execute(sql, params)

    return [_parse_row(JobPostingCard, row) for row in cursor.fetchall()]


def get_posting(conn, source: str, posting_id: str) -> JobPosting | None:
    row = conn.execute(
        """
        SELECT p.*, COALESCE(a.applied, 0) AS applied, a.applied_at
        FROM postings p
        LEFT JOIN applications a
            ON a.source = p.source AND  a.posting_id = p.posting_id
        WHERE p.source = ? AND p.posting_id = ?
    """,
        (source, posting_id),
    ).fetchone()

    if row is None:
        return None

    return _parse_row(JobPosting, row)


def now() -> str:
    return datetime.now(UTC).isoformat()


def _holds_no_data(path: Path) -> bool:
    """True if `path` is a SQLite file (possibly 0 bytes) whose tables, if any,
    are all empty apart from schema_version. False if it has rows, can't be read,
    or another program has it open (its -wal/-shm files exist)."""

    if any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm")):
        return False

    try:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return False

    try:
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if r[0] != "schema_version"
        ]

        return not any(
            conn.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone() for t in tables
        )
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def adopt_legacy_db(path: Path = DB_PATH, legacy: Path = LEGACY_DB_PATH) -> None:
    """Rename the database from its old name on first start. Call before opening
    any connection to `path`.

    If `path` already exists but holds no data (e.g. something opened it before
    the first start, which creates an empty file), it is replaced. A `path` with
    any rows, or one that can't be read, is kept and the old file ignored.

    Raises RuntimeError, leaving the old file untouched, if another program has
    it open.
    """

    if not legacy.exists():
        return

    if path.exists():
        if not _holds_no_data(path):
            logger.warning("Using %s; ignoring the old %s", path.name, legacy)
            return

        logger.warning("Replacing the empty %s with the old %s", path.name, legacy.name)
        path.unlink()

    # Fold the write-ahead log into the main file. SQLite deletes the -wal and
    # -shm files when the last connection closes, leaving one file to move.
    conn = sqlite3.connect(legacy)

    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()

    sidecars = [p for p in (Path(f"{legacy}-wal"), Path(f"{legacy}-shm")) if p.exists()]

    if sidecars:
        raise RuntimeError(
            f"Can't rename {legacy.name} to {path.name}: another program has it "
            f"open ({', '.join(p.name for p in sidecars)} still exist). Close it "
            "and restart."
        )

    try:
        legacy.rename(path)
    except OSError as e:
        raise RuntimeError(
            f"Can't rename {legacy.name} to {path.name}: {e}. Close any program "
            "using it and restart."
        ) from e

    logger.info("Renamed %s to %s", legacy.name, path.name)


def get_connection(path: str | Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")

    return conn


def save_postings(
    conn: sqlite3.Connection,
    postings: list[JobPosting],
    listing_only: Collection[str] = frozenset(),
) -> None:
    """Upsert `postings`. Those whose posting_id is in `listing_only` were built
    without their detail page, so a stored row keeps everything but its title
    and is only marked seen."""

    timestamp = now()

    def row(posting: JobPosting) -> tuple:
        return (
            posting.posting_id,
            posting.source,
            posting.company,
            posting.title,
            posting.job_url,
            posting.apply_url,
            posting.description,
            posting.compensation,
            posting.location,
            json.dumps(posting.stack),
            posting.remote,
            posting.workplace_type,
            posting.posted_at,
            timestamp if posting.description else None,
            timestamp,
            timestamp,
        )

    full = [row(p) for p in postings if p.posting_id not in listing_only]
    seen = [row(p) for p in postings if p.posting_id in listing_only]

    with conn:
        conn.executemany(POSTINGS_UPSERT, full)
        conn.executemany(POSTINGS_SEEN_UPSERT, seen)


def match_open_copies(
    conn: sqlite3.Connection,
    source: str,
    company: str | None,
    postings: list[JobPosting],
) -> dict[str, str]:
    """Map the ids of `postings` to the open stored posting with the same title
    and description, for roles already stored under another copy's id. Postings
    that are open under their own id, or have no description, aren't matched."""

    sql = """
        SELECT posting_id, title, description FROM postings
        WHERE source = ? AND closed_at IS NULL
    """
    params: list[str] = [source]

    if company is not None:
        sql += " AND company = ?"
        params.append(company)

    rows = conn.execute(f"{sql} ORDER BY first_seen, posting_id", params).fetchall()
    open_ids = {row["posting_id"] for row in rows}
    returned = {p.posting_id for p in postings}
    stored: dict[tuple[str, str], list[str]] = {}

    for row in rows:
        if row["description"] and row["posting_id"] not in returned:
            key = (row["title"], row["description"])
            stored.setdefault(key, []).append(row["posting_id"])

    matches: dict[str, str] = {}

    for p in postings:
        if p.posting_id in open_ids or not p.description:
            continue

        if ids := stored.get((p.title, p.description)):
            matches[p.posting_id] = ids.pop(0)

    return matches


def count_new_since(conn: sqlite3.Connection, timestamp: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM postings WHERE first_seen > ?", (timestamp,)
    ).fetchone()[0]


def get_extractions(
    conn: sqlite3.Connection, source: str, postings_ids: list[str]
) -> dict[str, ExtractedPosting]:
    if not postings_ids:
        return {}

    placeholders = ",".join("?" for _ in postings_ids)
    sql = f"""
        SELECT posting_id, is_job_posting, company, title, location, employment, compensation, stack, remote
        FROM extractions
        WHERE source = ? AND posting_id IN ({placeholders})
    """

    cursor = conn.execute(sql, (source, *postings_ids))
    out = {}

    for row in cursor.fetchall():
        data = dict(row)
        posting_id = data.pop("posting_id")
        data["stack"] = json.loads(data["stack"] or "[]")
        # The column is nullable, the model field isn't. NULL means not a job post.
        data["is_job_posting"] = bool(data["is_job_posting"])
        out[posting_id] = ExtractedPosting(**data)

    return out


def save_extractions(
    conn: sqlite3.Connection, source: str, extractions: dict[str, ExtractedPosting]
) -> None:
    timestamp = now()

    rows = [
        (
            posting_id,
            source,
            e.is_job_posting,
            e.company,
            e.title,
            e.location,
            e.employment,
            e.compensation,
            json.dumps(e.stack),
            e.remote,
            timestamp,
        )
        for posting_id, e in extractions.items()
    ]

    with conn:
        conn.executemany(EXTRACTIONS_UPSERT, rows)


def set_applied(
    conn: sqlite3.Connection, source: str, posting_id: str, applied: bool
) -> None:
    row = conn.execute(
        "SELECT company, title, job_url FROM postings WHERE source = ? AND posting_id = ?",
        (source, posting_id),
    ).fetchone()

    if row is None:
        raise ValueError(f"No posting {source}/{posting_id}")

    with conn:
        conn.execute(
            APPLICATION_UPSERT,
            (
                source,
                posting_id,
                int(applied),
                now() if applied else None,
                row["company"],
                row["title"],
                row["job_url"],
            ),
        )


def get_digest(
    conn: sqlite3.Connection, source: str, posting_id: str
) -> JobDigest | None:
    row = conn.execute(
        "SELECT digest FROM digests WHERE source = ? AND posting_id = ?",
        (source, posting_id),
    ).fetchone()

    if row is None:
        return None

    return JobDigest.model_validate_json(row["digest"])


def fill_compensation(
    conn: sqlite3.Connection, source: str, posting_id: str, compensation: str
) -> None:
    """Set a posting's compensation unless the scraper already found one."""
    with conn:
        conn.execute(
            "UPDATE postings SET compensation = ? "
            "WHERE source = ? AND posting_id = ? AND compensation IS NULL",
            (compensation, source, posting_id),
        )


def save_digest(
    conn: sqlite3.Connection,
    source: str,
    posting_id: str,
    digest: JobDigest,
    model: str,
) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO digests (source, posting_id, digest, model, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source, posting_id) DO UPDATE SET
                digest      = excluded.digest,
                model       = excluded.model,
                created_at  = excluded.created_at
            """,
            (source, posting_id, digest.model_dump_json(), model, now()),
        )


def count_open(conn: sqlite3.Connection, source: str, company: str | None) -> int:
    sql = "SELECT COUNT(*) FROM postings WHERE source = ? AND closed_at IS NULL"
    params: list[str] = [source]

    if company is not None:
        sql += " AND company = ?"
        params.append(company)

    return conn.execute(sql, params).fetchone()[0]


def close_unseen(
    conn: sqlite3.Connection, source: str, company: str | None, since: str
) -> int:
    sql = "UPDATE postings SET closed_at = ? WHERE source = ? AND last_seen < ? AND closed_at IS NULL"
    params: list[str] = [now(), source, since]

    if company is not None:
        sql += " AND company = ?"
        params.append(company)

    with conn:
        cursor = conn.execute(sql, params)

    return cursor.rowcount


def set_dismissed(
    conn: sqlite3.Connection, source: str, posting_id: str, dismissed: bool
) -> bool:
    with conn:
        cursor = conn.execute(
            "UPDATE postings SET dismissed_at = ? WHERE source = ? AND posting_id = ?",
            (now() if dismissed else None, source, posting_id),
        )

    return cursor.rowcount > 0


def close_stale(
    conn: sqlite3.Connection,
    days: int = 14,
    skip: list[tuple[str, str | None]] | None = None,
) -> int:
    """Close postings not seen for `days` days, except those from the
    (source, company) pairs in `skip`: scrapers that failed this run, whose
    postings weren't checked. company None means the whole source."""

    cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    sql = "UPDATE postings SET closed_at = ? WHERE closed_at IS NULL AND last_seen < ?"
    params: list = [now(), cutoff]

    for source, company in skip or []:
        if company is None:
            sql += " AND source != ?"
            params.append(source)
        else:
            sql += " AND NOT (source = ? AND company = ?)"
            params.extend((source, company))

    with conn:
        cursor = conn.execute(sql, params)

    return cursor.rowcount


def ids_with_description(
    conn: sqlite3.Connection,
    source: str,
    company: str | None,
    max_age_days: int = 30,
    refresh_limit: int = 3,
) -> frozenset[str]:
    """Postings whose stored description is recent enough to skip re-fetching.

    Up to `refresh_limit` open postings with a description older than
    `max_age_days` are left out (oldest first), so a few are re-fetched each run
    and edited postings eventually update. The limit is small because Workday
    detail requests are rate-limited (5 s apart, see workday.py).
    """
    where = "source = ? AND description IS NOT NULL AND description != ''"
    params: list = [source]

    if company is not None:
        where += " AND company = ?"
        params.append(company)

    known = {
        row[0]
        for row in conn.execute(
            f"SELECT posting_id FROM postings WHERE {where}", params
        )
    }

    # Closed and dismissed postings aren't shown, so don't spend requests on them.
    cutoff = (datetime.now(UTC) - timedelta(days=max_age_days)).isoformat()
    stale = conn.execute(
        f"""
        SELECT posting_id FROM postings
        WHERE {where} AND closed_at IS NULL AND dismissed_at IS NULL
            AND (description_fetched_at IS NULL OR description_fetched_at < ?)
        ORDER BY description_fetched_at
        LIMIT ?
        """,
        [*params, cutoff, refresh_limit],
    )

    return frozenset(known - {row[0] for row in stale})
