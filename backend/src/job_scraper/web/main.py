import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import (
    APIRouter,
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
from job_scraper.llm.outreach import generate_cover_letter, generate_outreach
from job_scraper.logging_setup import configure_logging
from job_scraper.migrations import migrate
from job_scraper.models import (
    AppliedState,
    AppliedUpdate,
    CoverLetter,
    JobDigest,
    JobPostingCard,
    JobPostingDetail,
    OutreachEmail,
    ScrapeStarted,
    ScrapeSummary,
)
from job_scraper.services.scrape import run_scrape
from job_scraper.web.deps import get_app_settings, get_db, get_http, get_llm
from job_scraper.web.jobs import ExclusiveJob, JobAlreadyRunningError
from job_scraper.web.security import BlockCrossSiteWritesMiddleware

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings: Settings = app.state.settings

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


scrape_job = ExclusiveJob("scrape", run_scrape)

router = APIRouter()

NO_DESCRIPTION = "Posting has no description"

LLM_ERROR_STATUS: dict[type[LLMError], int] = {
    LLMUnavailableError: 503,  # Ollama isn't running or can't be reached
    LLMTimeoutError: 504,  # Ollama is up but too slow
    LLMResponseError: 502,  # Ollama answered with an error or unusable output
    LLMPromptTooLongError: 500,  # num_ctx too small for the prompt; a config problem
}


async def llm_error_handler(request: Request, exc: LLMError) -> JSONResponse:
    status = LLM_ERROR_STATUS.get(type(exc), 502)
    logger.warning("%s %s failed: %s", request.method, request.url.path, exc)

    return JSONResponse(status_code=status, content={"detail": str(exc)})


@router.get("/postings")
def list_postings(
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
    title: Annotated[list[str] | None, Query()] = None,
    exclude: Annotated[list[str] | None, Query()] = None,
    description: Annotated[list[str] | None, Query()] = None,
    remote: bool = False,
    source: str | None = None,
    # Optional paging; without limit, every match is returned.
    limit: Annotated[int | None, Query(ge=1, le=1000)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[JobPostingCard]:
    return storage.search_postings(
        conn,
        title_include=title,
        title_exclude=exclude,
        description_include=description,
        remote_only=remote,
        source=source,
        limit=limit,
        offset=offset,
    )


@router.get("/postings/{source}/{posting_id}")
def get_posting(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> JobPostingDetail:
    posting = storage.get_posting(conn, source, posting_id)

    if posting is None:
        raise HTTPException(status_code=404, detail="Posting not found!")

    digest = storage.get_digest(conn, source, posting_id)

    return JobPostingDetail(**posting.model_dump(), digest=digest)


@router.post("/postings/{source}/{posting_id}/outreach")
async def generate_outreach_email(
    source: str,
    posting_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
    llm: Annotated[LLM, Depends(get_llm)],
) -> OutreachEmail:
    posting = await asyncio.to_thread(storage.get_posting, conn, source, posting_id)

    if posting is None:
        raise HTTPException(status_code=404, detail="Posting not found")

    # 422 everywhere: the posting exists but can't be processed without text.
    if not posting.description:
        raise HTTPException(status_code=422, detail=NO_DESCRIPTION)

    return await generate_outreach(llm, posting.description)


@router.post(
    "/scrape",
    status_code=202,
    responses={
        200: {
            "model": ScrapeSummary,
            "description": "Scrape finished (wait=true); body is the summary",
        },
        409: {"description": "A scrape is already running"},
    },
)
async def trigger_scrape(
    response: Response,
    http: Annotated[httpx.AsyncClient, Depends(get_http)],
    llm: Annotated[LLM, Depends(get_llm)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    wait: bool = False,
) -> ScrapeStarted | ScrapeSummary:
    try:
        task = scrape_job.start(http, llm, settings)
    except JobAlreadyRunningError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None

    if not wait:
        return ScrapeStarted(status="Scrape started in background.")

    # shield: if the client disconnects, this request is cancelled but the
    # scrape keeps running and still releases the lock when it finishes
    result = await asyncio.shield(task)
    response.status_code = 200

    return ScrapeSummary.model_validate(result)


@router.post("/postings/{source}/{posting_id}/digest")
async def create_digest(
    source: str,
    posting_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
    llm: Annotated[LLM, Depends(get_llm)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> JobDigest:
    posting = await asyncio.to_thread(storage.get_posting, conn, source, posting_id)

    if posting is None:
        raise HTTPException(status_code=404, detail="Posting not found")

    if not posting.description:
        raise HTTPException(status_code=422, detail=NO_DESCRIPTION)

    digest = await generate_digest(llm, posting.description)
    await asyncio.to_thread(
        storage.save_digest, conn, source, posting_id, digest, settings.ollama_model
    )

    if digest.compensation:
        await asyncio.to_thread(
            storage.fill_compensation, conn, source, posting_id, digest.compensation
        )

    return digest


@router.post("/postings/{source}/{posting_id}/cover-letter")
async def create_cover_letter(
    source: str,
    posting_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
    llm: Annotated[LLM, Depends(get_llm)],
) -> CoverLetter:
    posting = await asyncio.to_thread(storage.get_posting, conn, source, posting_id)

    if posting is None:
        raise HTTPException(status_code=404, detail="Posting not found")

    if not posting.description:
        raise HTTPException(status_code=422, detail=NO_DESCRIPTION)

    digest = await asyncio.to_thread(storage.get_digest, conn, source, posting_id)
    return await generate_cover_letter(
        llm, posting.description, digest, title=posting.title
    )


@router.put("/postings/{source}/{posting_id}/applied")
def mark_applied(
    source: str,
    posting_id: str,
    body: AppliedUpdate,
    conn: Annotated[sqlite3.Connection, Depends(get_db)],
) -> AppliedState:
    try:
        storage.set_applied(conn, source, posting_id, body.applied)
    except ValueError:
        raise HTTPException(status_code=404, detail="Posting not found!") from None

    return AppliedState(source=source, posting_id=posting_id, applied=body.applied)


@router.put("/postings/{source}/{posting_id}/restore", status_code=204)
def restore_posting(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> Response:
    if not storage.set_dismissed(conn, source, posting_id, False):
        raise HTTPException(status_code=404, detail="Posting not found!")

    return Response(status_code=204)


@router.delete("/postings/{source}/{posting_id}", status_code=204)
def dismiss_posting(
    source: str, posting_id: str, conn: Annotated[sqlite3.Connection, Depends(get_db)]
) -> Response:
    if not storage.set_dismissed(conn, source, posting_id, True):
        raise HTTPException(status_code=404, detail="Posting not found!")

    return Response(status_code=204)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Middleware is fixed once the app is built, so its settings
    are read here, when the server starts, not when this module is imported.

    Without `settings`, uses get_settings() (environment and backend/.env).
    With them, the lifespan, routes (via get_app_settings) and scrapes use these
    instead.
    """
    if settings is None:
        settings = get_settings()

    app = FastAPI(title="Job Scraper", lifespan=lifespan)
    app.state.settings = settings

    app.include_router(router)
    app.exception_handler(LLMError)(llm_error_handler)

    # Middleware added last runs first: host check, then cross-site check, then CORS.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Content-Type"],
        )

    app.add_middleware(
        BlockCrossSiteWritesMiddleware, allowed_origins=settings.cors_origins
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    return app
