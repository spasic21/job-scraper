import httpx

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, get_json
from job_scraper.scrapers.utility import (
    add_posting,
    clean_description,
    clean_location,
    extract_stack,
    format_salary,
)

URL = "https://remoteok.com/api"


class RemoteOkScraper(BaseScraper):
    source = "remoteok"
    closes_unseen = False

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(
            client,
            URL,
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )
        postings: list[JobPosting] = []

        for p in data:
            if "id" not in p or "position" not in p:  # skip the legal notice
                continue

            tags = " ".join(p.get("tags") or [])
            description = clean_description(p.get("description")) or ""
            compensation = format_salary(p.get("salary_min"), p.get("salary_max"))
            location = clean_location(p.get("location"))
            stack = extract_stack(f"{tags}\n{description}")

            add_posting(
                postings,
                self.label,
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

        return postings
