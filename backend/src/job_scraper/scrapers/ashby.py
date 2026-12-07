import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import (
    clean_description,
    extract_stack,
    is_retryable,
    to_utc_iso,
)

URL = "https://api.ashbyhq.com/posting-api/job-board"


class AshbyScraper:
    source = "ashby"

    def __init__(self, company: str):
        self.company = company

    @property
    def label(self) -> str:
        return f"{self.source}/{self.company}"

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=1, max=10),
        reraise=True,
    )
    async def _get_board(self, client: httpx.AsyncClient) -> httpx.Response:
        response = await client.get(
            f"{URL}/{self.company}?includeCompensation=true",
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )

        response.raise_for_status()

        return response

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        response = await self._get_board(client)
        postings: list[JobPosting] = []

        for p in response.json()["jobs"]:
            if p.get("isListed", True):
                description = clean_description(p.get("descriptionHtml")) or None
                compensation = (p.get("compensation") or {}).get(
                    "compensationTierSummary"
                )
                stack = extract_stack(p.get("descriptionPlain"))
                remote = (p.get("workplaceType") or "").lower() == "remote"

                postings.append(
                    JobPosting(
                        posting_id=p["id"],
                        source=self.source,
                        company=self.company,
                        title=p["title"],
                        job_url=p.get("jobUrl"),
                        apply_url=p.get("applyUrl"),
                        description=description,
                        compensation=compensation,
                        location=p.get("location"),
                        stack=stack,
                        remote=remote,
                        workplace_type=p.get("workplaceType"),
                        posted_at=to_utc_iso(p.get("publishedAt")),
                    )
                )

        return postings
