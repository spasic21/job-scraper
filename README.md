# Job Scraper

A personal job-hunt aggregator. A FastAPI backend scrapes job postings from
company job boards and job sites into a SQLite database, and uses a local LLM
(Ollama) to structure Hacker News posts, summarize job descriptions, and draft
outreach emails and cover letters. A React frontend lets you filter, sort, and
track the postings you've applied to.

Everything runs locally. No paid API is required.

## How it works

**Scraping.** Each source has a scraper class with an async
`fetch(client)` that returns a list of `JobPosting`s
(`backend/src/job_scraper/scrapers/`):

| Source | File | How it gets data |
|---|---|---|
| Ashby | `ashby.py` | Public job board API, per company |
| Greenhouse | `greenhouse.py` | Public job board API, per company |
| Lever | `lever.py` | Public postings API, per company |
| Workday | `workday.py` | The career site's CXS JSON API, per tenant, with keyword searches and facet filters taken from a career-site URL |
| Workable | `workable.py` | `jobs.workable.com` company API, per company, filtered by workplace, country, and department |
| Peraton | `peraton.py` | The career site's Typesense search (public search-only key) |
| Dice | `dice.py` | Search pages (job list embedded in the Next.js payload) plus detail pages (schema.org JSON-LD) |
| RemoteOK | `remoteok.py` | Public JSON API |
| Hacker News | `hackernews.py` | Latest monthly "Who is Hiring" thread via the Algolia HN Search API |

Companies, tenants, and search URLs are configured in `companies.yaml`, which
`scrapers/registry.py` loads. Add or remove entries there to change what gets
scraped.

**LLM features.** All LLM calls go through one Ollama client
(`backend/src/job_scraper/llm/client.py`) using structured outputs: the
response is constrained to a Pydantic model's JSON schema, and the schema is
also included in the system prompt so the model sees the field descriptions.

- **Extraction** (`llm/extraction.py`): turns freeform Hacker News comments
  into `company`, `title`, `location`, `compensation`, `stack`, `remote`, and
  flags comments that aren't job postings. Results are cached in an
  `extractions` table, so each comment is processed once.
- **Digests** (`llm/digest.py`): summarizes a posting into responsibilities,
  required and nice-to-have skills, compensation, work arrangement, and
  eligibility. Generated when you open a posting, then cached in a `digests`
  table. If a digest finds compensation the posting didn't list, it's written
  back to the posting.
- **Outreach emails and cover letters** (`llm/outreach.py`): drafted from your
  resume and the posting, with grounding rules (only claims the resume
  supports), a banned-phrase check with one targeted rewrite, and a list of
  requirements your resume doesn't cover.

**Storage.** Postings are upserted into SQLite (`backend/jobs.db`, created
automatically on startup) keyed by `(source, posting_id)`, with `first_seen`,
`last_seen`, and `posted_at` timestamps. Schema changes are applied through
numbered, append-only migrations in `migrations.py`. A separate `applications`
table tracks what you've applied to, independent of scraped data.

**Closing postings.** Postings are soft-deleted, never removed:

- `closed_at` is set automatically. After a successful scrape of a board, any
  of that board's postings that weren't seen are closed (skipped if the scrape
  returned less than half the previously open count, which usually means a
  partial failure). Postings unseen for 30 days are closed by a final sweep.
  A closed posting reopens if it shows up again.
- Scrapers that only see a window of recent results (Dice, RemoteOK) set
  `closes_unseen = False` and rely on the 30-day sweep.
- `dismissed_at` is set only by you (the "Not available" button) and is never
  cleared by scraping.
- Applied postings always stay visible.

**API.** The FastAPI app (`backend/src/job_scraper/web/main.py`):

| Endpoint | Description |
|---|---|
| `POST /scrape?wait=false` | Runs all scrapers. Runs in the background by default; pass `wait=true` to block and get a per-board summary (`-1` means that board failed; see the server log). |
| `GET /postings` | Search and filter postings: `title`, `exclude`, `description` (repeatable), `remote`, `source`, `limit`. Hides closed and dismissed postings unless applied. |
| `GET /postings/{source}/{posting_id}` | Full detail for one posting, including its cached digest. |
| `POST /postings/{source}/{posting_id}/digest` | Generate and cache a digest. |
| `POST /postings/{source}/{posting_id}/outreach` | Draft an outreach email. |
| `POST /postings/{source}/{posting_id}/cover-letter` | Draft a cover letter. |
| `PUT /postings/{source}/{posting_id}/applied?applied=true` | Mark a posting applied or not applied. |
| `DELETE /postings/{source}/{posting_id}` | Dismiss a posting. |
| `PUT /postings/{source}/{posting_id}/restore` | Restore a dismissed posting. |

**Frontend.** A single-page React app (`frontend/`) loads postings once and
filters and sorts them client-side: an **Open | Applied** toggle; filters for
title, source, remote, US location, and stack; and sorting by newest, pay,
company, title, or date applied. The detail view shows the digest, the full
description, and buttons to draft an email or cover letter. Marking a posting
applied or dismissing it updates the UI immediately and calls the API in the
background.

## Project structure

```
backend/
  src/job_scraper/
    scrapers/          # one class per source, plus registry.py and utility.py
    llm/               # Ollama client, extraction, digests, outreach
    services/scrape.py # scrape orchestration: run scrapers, save/close, LLM enrichment
    web/main.py        # routes and create_app()
    web/app.py         # server entry point: app = create_app()
    storage.py         # SQLite access (upserts, search, closing, applications)
    migrations.py      # numbered schema migrations
    models.py          # Pydantic models (JobPosting, JobDigest, ...)
    config.py          # settings (reads backend/.env)
  companies.yaml       # boards, tenants, and search URLs to scrape
  tests/               # pytest suite
  check_boards.py      # checks candidate Greenhouse/Lever/Ashby slugs for matching roles
  try_extract.py       # manual check of Hacker News extraction

frontend/
  src/
    api/               # fetch wrapper and typed API calls
    components/        # FilterBar, PostingList, PostingCard, PostingDetail, ViewToggle, SortSelect
    utils/             # sorting and date helpers
    types/             # hand-written types and generated OpenAPI types
    App.tsx            # top-level state, filtering, layout
```

## Setup

### Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Node.js (for the frontend)
- [Ollama](https://ollama.com/) with a model pulled. The default is
  `qwen3.5:9b`, which needs about 6 GB of VRAM:
  ```bash
  ollama pull qwen3.5:9b
  ```

### Backend

```bash
cd backend
uv sync
```

Copy `backend/.env.example` to `backend/.env` and fill it in. Every setting
has a default, so this is optional:

```
OLLAMA_HOST=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3.5:9b
RESUME_PATH=resume.docx
PERATON_API_KEY=
```

API keys go in `backend/.env`, never in `companies.yaml` or other tracked
files. `PERATON_API_KEY` is the public Typesense search key from Peraton's
careers site. Without it, the Peraton scraper is skipped.

`RESUME_PATH` points to your resume (`.docx` or `.txt`), used for outreach
emails and cover letters. **Keep it out of git**: it's listed in
`.gitignore` because it contains your contact details.

Run the dev server:

```bash
uv run fastapi dev
```

The API is served at `http://localhost:8000` (interactive docs at `/docs`).
On startup it creates and migrates `backend/jobs.db` automatically.
An existing `backend/stories.db` (the database's old name) is renamed on the
first start.

Run the tests:

```bash
uv run pytest
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

The dev server runs on Vite's default port and proxies `/api/*` to
`http://localhost:8000` (see `vite.config.ts`), so start the backend first.

Other scripts:

```bash
npm run build     # production build
npm run lint      # eslint
npm run gen:api   # regenerate src/types/api.ts from the running backend's OpenAPI schema
```

## Typical workflow

1. Start Ollama and the backend, then trigger a scrape:
   `curl -X POST "http://localhost:8000/scrape?wait=true"`.
2. Start the frontend and browse the results at `http://localhost:5173`.
3. Open a posting to get its digest, and draft an email or cover letter if
   it's a fit.
4. Mark postings applied as you go. That state persists in SQLite and
   survives re-scrapes.
5. Re-run `/scrape` about once a day to pick up new postings. Existing ones
   are updated in place, and ones that disappear are closed.

## Scraping etiquette

Every source is either a public API or a page allowed by the site's
`robots.txt`. Keep it that way when adding sources:

- Check `robots.txt` first. Dice disallows query-string searches
  (`/jobs?q=...`) and the apply redirect, so the Dice scraper only accepts
  `/jobs` or `/jobs/q-<keyword>-jobs` URLs and rejects anything with `?q=`.
  Workable disallows its search pages, so Workable companies are added by
  hand and scraped through the company API.
- Keep request volume low: one scrape a day, limited concurrency, and
  exponential backoff on retries.
- Search keys found in a site's frontend (like Peraton's Typesense key) are
  used only for the searches the site itself runs.

## Notes

- **Ollama:** keep `think=False` for Qwen models (much faster), and make every
  field in LLM-facing models required. Small models skip optional fields.
- **VRAM:** other GPU apps (games, editor extensions running their own Ollama
  models) can push the model out of memory and crash requests. Check with
  `ollama ps`.
- **Timestamps** are stored as UTC ISO strings and compared as text, so always
  write them with the shared helpers.

See `job-scraper-roadmap.md` for planned features.