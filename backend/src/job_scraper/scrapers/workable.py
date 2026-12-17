import logging
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import (
    clean_description,
    extract_stack,
    is_retryable,
    to_utc_iso,
)

logger = logging.getLogger(__name__)

API = "https://jobs.workable.com/api/v1/companies"
HEADERS = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}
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


class WorkableScraper:
    source = "workable"

    def __init__(self, id: str, company: str, filters: dict[str, Any] | None = None):
        self.id = id
        self.company = company
        self.filters = {**DEFAULT_FILTERS, **(filters or {})}

    @property
    def label(self) -> str:
        return f"{self.source}/{self.company}"

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=1, max=10),
        reraise=True,
    )
    async def _get_company(self, client: httpx.AsyncClient) -> dict:
        response = await client.get(f"{API}/{self.id}", headers=HEADERS, timeout=20)

        response.raise_for_status()

        return response.json()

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

        return not departments or job.get("departments") in departments

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        data = await self._get_company(client)
        jobs = data.get("jobs") or []

        if len(jobs) < (data.get("totalSize") or 0):
            logger.warning(
                "workable_jobs/%s: got %d of %d jobs; endpoint may be paginated",
                self.company,
                len(jobs),
                data.get("totalSize"),
            )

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

            postings.append(
                JobPosting(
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
                    posted_at=to_utc_iso(job.get("published")),
                )
            )

        logger.info(
            "workable_jobs/%s: %d postings (%d listings)",
            self.company,
            len(postings),
            len(jobs),
        )

        return postings
