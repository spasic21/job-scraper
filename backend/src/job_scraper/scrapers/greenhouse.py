import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import (
    clean_description,
    extract_stack,
    is_remote,
    is_retryable,
    to_utc_iso,
)

URL = "https://boards-api.greenhouse.io/v1/boards"


class GreenhouseScraper:
    source = "greenhouse"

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
            f"{URL}/{self.company}/jobs",
            params={"content": "true"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=30,
        )

        response.raise_for_status()

        return response

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        response = await self._get_board(client)
        postings: list[JobPosting] = []

        for p in response.json()["jobs"]:
            description = clean_description(p.get("content"))
            location = (p.get("location") or {}).get("name")
            stack = extract_stack(description)
            remote = is_remote(location)

            postings.append(
                JobPosting(
                    posting_id=str(p["id"]),
                    source=self.source,
                    company=self.company,
                    title=p["title"],
                    job_url=p.get("absolute_url"),
                    description=description,
                    location=location,
                    stack=stack,
                    remote=remote,
                    posted_at=to_utc_iso(p.get("first_published")),
                )
            )

        return postings
