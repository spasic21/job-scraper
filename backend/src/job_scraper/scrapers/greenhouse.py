import httpx

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, get_json
from job_scraper.scrapers.utility import (
    add_posting,
    clean_description,
    extract_stack,
    is_remote,
    to_utc_iso,
)

URL = "https://boards-api.greenhouse.io/v1/boards"


class GreenhouseScraper(BaseScraper):
    source = "greenhouse"

    def __init__(self, company: str):
        self.company = company

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(
            client,
            f"{URL}/{self.company}/jobs",
            params={"content": "true"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=30,
        )
        postings: list[JobPosting] = []

        for p in data["jobs"]:
            description = clean_description(p.get("content"))
            location = (p.get("location") or {}).get("name")
            stack = extract_stack(description)
            remote = is_remote(location)

            add_posting(
                postings,
                self.label,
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

        return postings
