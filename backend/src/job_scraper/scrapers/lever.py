import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import (
    clean_description,
    extract_stack,
    format_salary,
    is_retryable,
    to_utc_iso,
)

URL = "https://api.lever.co/v0/postings"


class LeverScraper:
    source = "lever"

    def __init__(self, company: str):
        self.company = company

    @property
    def label(self) -> str:
        return f"{self.source}/{self.company}"

    def _lists_to_text(self, lists: list[dict] | None) -> str:
        if not lists:
            return ""

        sections = []

        for section in lists:
            heading = section.get("text") or ""
            body = clean_description(section.get("content")) or ""
            sections.append(f"{heading}\n{body}".strip())

        return "\n\n".join(s for s in sections if s).strip()

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=1, max=10),
        reraise=True,
    )
    async def _get_board(self, client: httpx.AsyncClient) -> httpx.Response:
        response = await client.get(
            f"{URL}/{self.company}?mode=json",
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )

        response.raise_for_status()

        return response

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        response = await self._get_board(client)
        postings: list[JobPosting] = []

        for p in response.json():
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

            postings.append(
                JobPosting(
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
            )

        return postings
