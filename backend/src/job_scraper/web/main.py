import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from job_scraper import storage
from job_scraper.config import settings
from job_scraper.llm.digest import generate_digest
from job_scraper.llm.extraction import extract_batch
from job_scraper.llm.outreach import generate_cover_letter, generate_outreach
from job_scraper.migrations import migrate
from job_scraper.models import (
    CoverLetter,
    JobDigest,
    JobPosting,
    JobPostingCard,
    JobPostingDetail,
    OutreachEmail,
)
from job_scraper.scrapers.registry import get_scrapers
from job_scraper.web.deps import get_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = storage.get_connection()
    # storage.init_db(conn)
    migrate(conn)
    conn.close()
    logger.info("Database Initialized")
    yield


async def enrich(
    conn: sqlite3.Connection, postings: list[JobPosting]
) -> list[JobPosting]:
    ids = [p.posting_id for p in postings]
    cached = storage.get_extractions(conn, "hackernews", ids)

    missing = {
        p.posting_id: p.description
        for p in postings
        if p.posting_id not in cached and p.description
    }

    logger.info("extraction: %d cached, %d to extract", len(cached), len(missing))

    fresh = await extract_batch(
        missing,
        on_result=lambda posting_id, extraction: storage.save_extractions(
            conn, "hackernews", {posting_id: extraction}
        ),
    )

    extractions = {**cached, **fresh}
    out: list[JobPosting] = []

    for p in postings:
        extraction = extractions.get(p.posting_id)

        if extraction is None:
            out.append(p)
            continue

        if not extraction.is_job_posting:
            continue

        out.append(
            p.model_copy(
                update={
                    "company": extraction.company or p.company,
                    "title": extraction.title or p.title,
                    "location": extraction.location or p.location,
                    "compensation": extraction.compensation or p.compensation,
                    "stack": extraction.stack,
                    "remote": extraction.remote
                    if extraction.remote is not None
                    else p.remote,
                }
            )
        )

    return out


async def run_scrape() -> dict:
    conn = storage.get_connection()

    try:
        started = storage.now()
        scrapers = get_scrapers()
        semaphore = asyncio.Semaphore(5)

        async with httpx.AsyncClient(timeout=30) as client:

            async def scrape_one(scraper) -> tuple[str, int]:
                try:
                    async with semaphore:
                        postings = await scraper.fetch(client)

                    if scraper.source == "hackernews":
                        postings = await enrich(conn, postings)

                    company = getattr(scraper, "company", None)
                    previously_open = storage.count_open(conn, scraper.source, company)

                    storage.save_postings(conn, postings)

                    if getattr(scraper, "closes_unseen", True) and postings and len(postings) >= previously_open * 0.5:
                        closed = storage.close_unseen(
                            conn, scraper.source, company, started
                        )

                        if closed:
                            logger.info("%s: closed %d postings", scraper.label, closed)
                    elif previously_open:
                        logger.warning(
                            "%s: returned %d postings but %d were open; not closing any",
                            scraper.label,
                            len(postings),
                            previously_open,
                        )

                    return scraper.label, len(postings)
                except Exception:
                    logger.exception("Scraper failed: %s", scraper.label)
                    raise

            fetched = await asyncio.gather(
                *(scrape_one(s) for s in scrapers), return_exceptions=True
            )

        stale = storage.close_stale(conn, days=30)

        if stale:
            logger.info("Closed %d postings not seen in 30 days", stale)

        results: dict[str, int] = {}

        for scraper, result in zip(scrapers, fetched):
            if isinstance(result, BaseException):
                results[scraper.label] = -1
            else:
                label, count = result
                results[label] = count

        new = storage.new_posting_since(conn, started)

        return {
            "scraped": results,
            "new_postings": len(new),
            "started": started,
            "closed": stale,
        }
    finally:
        conn.close()


app = FastAPI(title="Job Scraper", lifespan=lifespan)

# Use this only for local dev only
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/slow")
async def slow():
    await asyncio.sleep(5)
    return {"message": "This endpoint simulates a slow response."}


@app.get("/postings")
def list_postings(
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
    title: Annotated[list[str] | None, Query()] = None,
    exclude: Annotated[list[str] | None, Query()] = None,
    description: Annotated[list[str] | None, Query()] = None,
    remote: bool = False,
    source: str | None = None,
) -> list[JobPostingCard]:
    return storage.search_postings(
        conn,
        title_include=title,
        title_exclude=exclude,
        description_include=description,
        remote_only=remote,
        source=source,
    )


@app.get("/postings/{source}/{posting_id}")
def get_posting(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> JobPostingDetail:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None:
        raise HTTPException(status_code=404, detail="Posting not found!")

    digest = storage.get_digest(conn, source, posting_id)

    return JobPostingDetail(**posting.model_dump(), digest=digest)


@app.post("/postings/{source}/{posting_id}/outreach")
async def generate_outreach_email(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> OutreachEmail:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None:
        raise HTTPException(404, "Posting not found")
    if not posting.description:
        raise HTTPException(400, "Posting has no description")

    email = await generate_outreach(posting.description)

    if email is None:
        raise HTTPException(502, "Failed to generate outreach email")

    return email


@app.post("/scrape")
async def trigger_scrape(background: BackgroundTasks, wait: bool = False) -> dict:
    if wait:
        return await run_scrape()

    background.add_task(run_scrape)

    return {"status": "Scrape started in background."}


@app.post("/postings/{source}/{posting_id}/digest")
async def create_digest(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> JobDigest:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None:
        raise HTTPException(status_code=404, detail="Posting not found")

    if not posting.description:
        raise HTTPException(status_code=422, detail="Posting has no description")

    digest = await generate_digest(posting.description)

    if digest is None:
        raise HTTPException(status_code=502, detail="Failed to generate digest")

    storage.save_digest(conn, source, posting_id, digest, settings.ollama_model)

    if posting.compensation is None and digest.compensation:
        with conn:
            conn.execute(
                "UPDATE postings SET compensation = ? WHERE source = ? and posting_id = ?",
                (digest.compensation, source, posting_id),
            )

    return digest


@app.post("/postings/{source}/{posting_id}/cover-letter")
async def create_cover_letter(
    source: str,
    posting_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
) -> CoverLetter:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None or not posting.description:
        raise HTTPException(status_code=404, detail="Posting or description not found")

    digest = storage.get_digest(conn, source, posting_id)
    letter = await generate_cover_letter(posting.description, digest)

    if letter is None:
        raise HTTPException(status_code=502, detail="Cover letter generation failed")

    return letter


@app.put("/postings/{source}/{posting_id}/applied")
def mark_applied(
    source: str,
    posting_id: str,
    applied: bool,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
) -> dict:
    try:
        storage.set_applied(conn, source, posting_id, applied)
    except ValueError:
        raise HTTPException(status_code=404, detail="Posting not found!")

    return {"source": source, "posting_id": posting_id, "applied": applied}


@app.put("/postings/{source}/{posting_id}/restore", status_code=204)
def restore_posting(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> Response:
    if not storage.set_dismissed(conn, source, posting_id, False):
        raise HTTPException(status_code=404, detail="Posting not found!")

    return Response(status_code=204)


@app.delete("/postings/{source}/{posting_id}", status_code=204)
def dismiss_posting(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> Response:
    if not storage.set_dismissed(conn, source, posting_id, True):
        raise HTTPException(status_code=404, detail="Posting not found!")

    return Response(status_code=204)
