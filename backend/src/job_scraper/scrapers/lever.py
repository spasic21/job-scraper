import httpx

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, get_json
from job_scraper.scrapers.utility import (
    add_posting,
    clean_description,
    extract_stack,
    format_salary,
    to_utc_iso,
)

URL = "https://api.lever.co/v0/postings"


class LeverScraper(BaseScraper):
    source = "lever"

    def __init__(self, company: str):
        self.company = company

    def _lists_to_text(self, lists: list[dict] | None) -> str:
        if not lists:
            return ""

        sections = []

        for section in lists:
            heading = section.get("text") or ""
            body = clean_description(section.get("content")) or ""
            sections.append(f"{heading}\n{body}".strip())

        return "\n\n".join(s for s in sections if s).strip()

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(
            client,
            f"{URL}/{self.company}?mode=json",
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )
        postings: list[JobPosting] = []

        for p in data:
            description_parts = [
                clean_description(p.get("description")) or None,
                self._lists_to_text(p.get("lists")),
            ]
            description = (
                "\n\n".join(part for part in description_parts if part) or None
            )
            stack = extract_stack(description)
            salary = p.get("salaryRange") or {}
            compensation = format_salary(salary.get("min"), salary.get("max"))
            remote = (p.get("workplaceType") or "").lower() == "remote"

            add_posting(
                postings,
                self.label,
                posting_id=p["id"],
                source=self.source,
                company=self.company,
                title=p["text"],
                job_url=p.get("hostedUrl"),
                apply_url=p.get("applyUrl"),
                description=description,
                compensation=compensation,
                location=(p.get("categories") or {}).get("location"),
                stack=stack,
                remote=remote,
                workplace_type=p.get("workplaceType"),
                posted_at=to_utc_iso(p.get("createdAt")),
            )

        return postings
