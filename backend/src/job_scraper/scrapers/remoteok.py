import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import (
    clean_description,
    clean_location,
    extract_stack,
    format_salary,
    is_retryable,
)

URL = "https://remoteok.com/api"


class RemoteOkScraper:
    source = "remoteok"
    label = "remoteok"
    closes_unseen = False

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=1, max=10),
        reraise=True,
    )
    async def _get_board(self, client: httpx.AsyncClient) -> httpx.Response:
        response = await client.get(
            f"{URL}",
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )

        response.raise_for_status()

        return response

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        response = await self._get_board(client)
        postings: list[JobPosting] = []

        for p in response.json():
            if "id" not in p or "position" not in p:  # skip the legal notice
                continue

            tags = " ".join(p.get("tags") or [])
            description = clean_description(p.get("description")) or ""
            compensation = format_salary(p.get("salary_min"), p.get("salary_max"))
            location = clean_location(p.get("location"))
            stack = extract_stack(f"{tags}\n{description}")

            postings.append(
                JobPosting(
                    posting_id=str(p["id"]),
                    source=self.source,
                    company=p["company"],
                    title=p["position"],
                    job_url=p["url"],
                    apply_url=p.get("apply_url"),
                    description=description,
                    compensation=compensation,
                    location=location,
                    stack=stack,
                    remote=True,
                    workplace_type="Remote",
                )
            )

        return postings
