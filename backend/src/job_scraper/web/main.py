import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from job_scraper import storage
from job_scraper.config import Settings, get_settings
from job_scraper.llm.client import (
    LLM,
    LLMError,
    LLMPromptTooLongError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from job_scraper.llm.digest import generate_digest
from job_scraper.llm.extraction import extract_batch
from job_scraper.llm.outreach import generate_cover_letter, generate_outreach
from job_scraper.logging_setup import configure_logging
from job_scraper.migrations import migrate
from job_scraper.models import (
    CoverLetter,
    JobDigest,
    JobPosting,
    JobPostingCard,
    JobPostingDetail,
    OutreachEmail,
)
from job_scraper.scrapers.base import Scraper
from job_scraper.scrapers.registry import get_scrapers
from job_scraper.web.deps import get_db, get_http, get_llm
from job_scraper.web.jobs import ExclusiveJob, JobAlreadyRunningError
from job_scraper.web.security import BlockCrossSiteWritesMiddleware

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings = get_settings()

    storage.adopt_legacy_db()
    conn = storage.get_connection()
    migrate(conn)
    conn.close()
    logger.info("Database Initialized")

    # Shared clients for the app's lifetime; reached through get_llm / get_http.
    app.state.llm = LLM.from_settings(settings)
    app.state.http = httpx.AsyncClient(timeout=30)

    try:
        yield
    finally:
        # Stop a scrape still running at shutdown so its connections close
        # cleanly, then close the clients it was using.
        await scrape_job.cancel()
        await app.state.http.aclose()
        await app.state.llm.aclose()


async def enrich(
    conn: sqlite3.Connection, llm: LLM, postings: list[JobPosting]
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
        llm,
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


async def run_scrape(client: httpx.AsyncClient, llm: LLM) -> dict:
    conn = storage.get_connection()

    try:
        started = storage.now()
        scrapers = get_scrapers()
        semaphore = asyncio.Semaphore(5)

        async def scrape_one(scraper: Scraper) -> tuple[str, int]:
            try:
                company = scraper.company

                # Scrapers with rate-limited detail pages skip the ones
                # already stored (Workday).
                if scraper.wants_known_ids:
                    scraper.known_ids = storage.ids_with_description(
                        conn, scraper.source, company
                    )

                async with semaphore:
                    postings = await scraper.fetch(client)

                if scraper.source == "hackernews":
                    postings = await enrich(conn, llm, postings)

                previously_open = storage.count_open(conn, scraper.source, company)

                storage.save_postings(conn, postings)

                if scraper.closes_unseen and postings and len(postings) >= previously_open * 0.5:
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

        # Don't close postings that a failed scraper couldn't check.
        failed = [
            (s.source, s.company)
            for s, result in zip(scrapers, fetched)
            if isinstance(result, BaseException)
        ]
        stale = storage.close_stale(conn, days=30, skip=failed)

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


scrape_job = ExclusiveJob("scrape", run_scrape)

app = FastAPI(title="Job Scraper", lifespan=lifespan)

# Middleware is fixed when the app is built, so these two settings are read at
# import. Everything else reads settings at startup or per request.
_settings = get_settings()

# Middleware added last runs first: host check, then cross-site check, then CORS.
if _settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type"],
    )

app.add_middleware(BlockCrossSiteWritesMiddleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_settings.allowed_hosts)

LLM_ERROR_STATUS: dict[type[LLMError], int] = {
    LLMUnavailableError: 503,  # Ollama isn't running or can't be reached
    LLMTimeoutError: 504,  # Ollama is up but too slow
    LLMResponseError: 502,  # Ollama answered with an error or unusable output
    LLMPromptTooLongError: 500,  # num_ctx too small for the prompt; a config problem
}


@app.exception_handler(LLMError)
async def llm_error_handler(request: Request, exc: LLMError) -> JSONResponse:
    status = LLM_ERROR_STATUS.get(type(exc), 502)
    logger.warning("%s %s failed: %s", request.method, request.url.path, exc)

    return JSONResponse(status_code=status, content={"detail": str(exc)})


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
    source: str,
    posting_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
    llm: Annotated[LLM, Depends(get_llm)],
) -> OutreachEmail:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None:
        raise HTTPException(404, "Posting not found")
    if not posting.description:
        raise HTTPException(400, "Posting has no description")

    return await generate_outreach(llm, posting.description)


@app.post(
    "/scrape",
    status_code=202,
    responses={
        200: {"description": "Scrape finished (wait=true); body is the summary"},
        409: {"description": "A scrape is already running"},
    },
)
async def trigger_scrape(
    response: Response,
    http: Annotated[httpx.AsyncClient, Depends(get_http)],
    llm: Annotated[LLM, Depends(get_llm)],
    wait: bool = False,
) -> dict:
    try:
        task = scrape_job.start(http, llm)
    except JobAlreadyRunningError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None

    if not wait:
        return {"status": "Scrape started in background."}

    # shield: if the client disconnects, this request is cancelled but the
    # scrape keeps running and still releases the lock when it finishes
    result = await asyncio.shield(task)
    response.status_code = 200

    return result


@app.post("/postings/{source}/{posting_id}/digest")
async def create_digest(
    source: str,
    posting_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
    llm: Annotated[LLM, Depends(get_llm)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JobDigest:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None:
        raise HTTPException(status_code=404, detail="Posting not found")

    if not posting.description:
        raise HTTPException(status_code=422, detail="Posting has no description")

    digest = await generate_digest(llm, posting.description)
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
    llm: Annotated[LLM, Depends(get_llm)],
) -> CoverLetter:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None or not posting.description:
        raise HTTPException(status_code=404, detail="Posting or description not found")

    digest = storage.get_digest(conn, source, posting_id)
    return await generate_cover_letter(
        llm, posting.description, digest, title=posting.title
    )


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
