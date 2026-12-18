import sqlite3
from collections.abc import Generator

import httpx
from fastapi import Request

from job_scraper import storage
from job_scraper.config import Settings
from job_scraper.llm.client import LLM


def get_db() -> Generator[sqlite3.Connection]:
    conn = storage.get_connection()

    try:
        yield conn
    finally:
        conn.close()


# Set by create_app (web/main.py). Routes use this rather than get_settings(),
# so an app built with create_app(Settings(...)) uses those settings throughout.
def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


# Created in lifespan (web/main.py) and closed on shutdown.
def get_llm(request: Request) -> LLM:
    return request.app.state.llm


def get_http(request: Request) -> httpx.AsyncClient:
    return request.app.state.http
