import httpx

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, get_json
from job_scraper.scrapers.utility import (
    add_posting,
    clean_description,
    extract_stack,
    to_utc_iso,
)

URL = "https://api.ashbyhq.com/posting-api/job-board"


class AshbyScraper(BaseScraper):
    source = "ashby"

    def __init__(self, company: str):
        self.company = company

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(
            client,
            f"{URL}/{self.company}?includeCompensation=true",
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )
        postings: list[JobPosting] = []

        for p in data["jobs"]:
            if p.get("isListed", True):
                description = clean_description(p.get("descriptionHtml")) or None
                compensation = (p.get("compensation") or {}).get(
                    "compensationTierSummary"
                )
                stack = extract_stack(p.get("descriptionPlain"))
                remote = (p.get("workplaceType") or "").lower() == "remote"

                add_posting(
                    postings,
                    self.label,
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

        return postings
