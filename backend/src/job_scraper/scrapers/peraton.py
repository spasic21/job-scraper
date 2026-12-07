import logging
import re
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import clean_description, extract_stack, is_retryable

logger = logging.getLogger(__name__)

PER_PAGE = 20
CATEGORIES = ["Information Technology", "Engineering"]
JOB_URL = "https://careers.peraton.com/jobs/{slug}"
SALARY = re.compile(r"\$[\d,]+\s*-\s*\$[\d,]+")


class PeratonScraper:
    source = "peraton"
    company = "peraton"

    def __init__(self, host: str, api_key: str) -> None:
        self.url = f"https://{host}/multi_search"
        self.headers = {"X-TYPESENSE-API-KEY": api_key}

    @property
    def label(self) -> str:
        return f"{self.source}/{self.company}"

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=2, max=20),
        reraise=True,
    )
    async def _search(self, client: httpx.AsyncClient, page: int) -> dict[str, Any]:
        categories = ",".join(f"`{c}`" for c in CATEGORIES)
        body = {
            "searches": [
                {
                    "collection": "jobs",
                    "q": "*",
                    "query_by": "name",
                    "filter_by": f"workplace-txt:=Remote && position-category-ref-txt:=[{categories}]",
                    "per_page": PER_PAGE,
                    "page": page,
                }
            ]
        }

        response = await client.post(self.url, json=body, headers=self.headers)

        response.raise_for_status()

        result = response.json()["results"][0]

        # multi_search returns 200 even when an inner search fails
        if "error" in result:
            raise ValueError(f"Typesense search failed: {result['error']}")

        return result

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        docs: list[dict[str, Any]] = []
        page = 1
        
        while True:
            result = await self._search(client, page)
            docs.extend(hit["document"] for hit in result["hits"])

            if page * PER_PAGE >= result["found"]:
                break

            page += 1    

        logger.info("peraton: %d postings", len(docs))

        return [self._to_posting(doc) for doc in docs]

    def _to_posting(self, doc: dict[str, Any]) -> JobPosting:
        clearance = doc.get("clearance-ref-txt") or "Not listed"
        html = (
            f"<p>Clearance: {clearance}</p>"
            + (doc.get("responsibilities") or "")
            + (doc.get("qualifications") or "")
        )
        description = clean_description(html)
        salary = SALARY.search(doc.get("target-salary-range") or "")
        stack = extract_stack(description)

        return JobPosting(
            posting_id=f"peraton_{doc['id']}",
            source=self.source,
            company=self.company,
            title=doc["name"],
            job_url=JOB_URL.format(slug=doc["slug"]),
            apply_url=doc.get("icims-apply-url"),
            location="Remote, United States",
            remote=doc.get("workplace-txt") == "Remote",
            workplace_type=doc.get("workplace-txt"),
            compensation=salary.group(0) if salary else None,
            stack=stack,
            description=description,
            posted_at=None,
        )
