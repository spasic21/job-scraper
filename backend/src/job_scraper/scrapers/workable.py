import logging
from typing import Any

import httpx

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, get_json
from job_scraper.scrapers.utility import (
    add_posting,
    clean_description,
    extract_stack,
    to_utc_iso,
)

logger = logging.getLogger(__name__)

API = "https://jobs.workable.com/api/v1/companies"
HEADERS = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}
# Pages hold 20 jobs. The cap only guards against a token that never runs out;
# the biggest board configured (bask-health) has ~600 jobs.
MAX_PAGES = 100
DEFAULT_FILTERS: dict[str, Any] = {
    "workplace": ["remote"],
    "countries": ["United States"],
}

SECTIONS = (
    ("description", ""),
    ("requirementsSection", "Requirements"),
    ("benefitsSection", "Benefits"),
)


def _description_html(info: dict) -> str:
    parts = []

    for key, heading in SECTIONS:
        html = info.get(key)

        if html:
            parts.append(f"<h3>{heading}</h3>{html}" if heading else html)

    return "".join(parts)


class WorkableScraper(BaseScraper):
    source = "workable"
    # fetch() saves one posting per role, under its oldest city copy's id.
    merges_copies = True

    def __init__(self, id: str, company: str, filters: dict[str, Any] | None = None):
        self.id = id
        self.company = company
        self.filters = {**DEFAULT_FILTERS, **(filters or {})}

    async def _list_jobs(self, client: httpx.AsyncClient) -> list[dict]:
        """Every job on the board, following nextPageToken across pages."""

        jobs: list[dict] = []
        seen: set[str] = set()
        total = 0
        token = None
        stopped_early = False

        for _ in range(MAX_PAGES):
            data = await get_json(
                client,
                f"{API}/{self.id}",
                # The token goes back as ?pageToken= (checked against the live
                # API). Unknown parameters are ignored and return page 1 again.
                params={"pageToken": token} if token else None,
                headers=HEADERS,
                timeout=20,
            )
            total = data.get("totalSize") or total
            new = []

            for job in data.get("jobs") or []:
                if job["id"] not in seen:
                    seen.add(job["id"])
                    new.append(job)

            jobs.extend(new)
            token = data.get("nextPageToken")

            if not token:
                break
            if not new:
                # Same jobs as before: the token isn't being honoured.
                logger.warning("%s: page repeated earlier jobs; stopping", self.label)
                stopped_early = True
                break
        else:
            logger.warning("%s: stopped after %d pages", self.label, MAX_PAGES)
            stopped_early = True

        # Stopping early is fine if every job was read; without a total there's
        # no way to tell, so count it as partial.
        self.complete = len(jobs) >= total and not (stopped_early and not total)

        if len(jobs) < total:
            logger.warning("%s: got %d of %d jobs", self.label, len(jobs), total)

        return jobs

    def _keep(self, job: dict) -> bool:
        if job.get("state") != "published":
            return False
        if (
            self.filters.get("workplace")
            and job.get("workplace") not in self.filters["workplace"]
        ):
            return False

        country = (job.get("location") or {}).get("countryName")

        if self.filters.get("countries") and country not in self.filters["countries"]:
            return False

        departments = self.filters.get("departments")

        # The API field is singular ("department": "R&D"); the filter is a list.
        return not departments or job.get("department") in departments

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        jobs = await self._list_jobs(client)

        # The same role is listed once per city: group copies by title + description
        groups: dict[tuple[str, str], list[dict]] = {}

        for job in filter(self._keep, jobs):
            key = (job.get("title") or "", job.get("description") or "")
            groups.setdefault(key, []).append(job)

        postings: list[JobPosting] = []

        for copies in groups.values():
            job = min(copies, key=lambda j: j.get("created") or "")
            html = _description_html(job)
            description = clean_description(html) if html else None
            cities = sorted(
                {
                    c
                    for c in ((j.get("location") or {}).get("city") for j in copies)
                    if c
                }
            )
            country = (job.get("location") or {}).get("countryName") or ""
            workplace = job.get("workplace")
            stack = extract_stack(f"{job['title']}\n{description or ''}")

            location = ", ".join(
                p for p in ("Remote" if workplace == "remote" else "", country) if p
            )

            if cities:
                location = (
                    f"{location} ({', '.join(cities)})"
                    if location
                    else ", ".join(cities)
                )

            add_posting(
                postings,
                self.label,
                posting_id=f"{self.company}_{job['id']}",
                source=self.source,
                company=self.company,
                title=job["title"],
                job_url=job["url"],
                apply_url=job["url"],
                location=location or None,
                description=description,
                stack=stack,
                remote=workplace == "remote",
                workplace_type=workplace,
                # Jobs have "created" and "updated"; no "published" date.
                posted_at=to_utc_iso(job.get("created")),
            )

        logger.info(
            "%s: %d postings (%d listings)",
            self.label,
            len(postings),
            len(jobs),
        )

        return postings
