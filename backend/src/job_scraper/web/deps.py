import sqlite3
from collections.abc import Generator

from job_scraper import storage


def get_db() -> Generator[sqlite3.Connection, None, None]:
    conn = storage.get_connection()

    try:
        yield conn
    finally:
        conn.close()
