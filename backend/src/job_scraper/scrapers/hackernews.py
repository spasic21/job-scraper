import re

import httpx
from bs4 import BeautifulSoup
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from job_scraper.models import JobPosting
from job_scraper.scrapers.utility import clean_description, is_retryable

URL = "https://news.ycombinator.com/"
LATEST_THREAD_URL = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5"
COMMENTS_URL = "https://hn.algolia.com/api/v1/search?tags=comment,story_{story_id}&hitsPerPage=1000"

CRAWL_DELAY = 30

EMPLOYMENT = re.compile(r"full[- ]?time|part[- ]?time|contract", re.IGNORECASE)
WORKPLACE = re.compile(r"\bremote\b", re.IGNORECASE)
SALARY = re.compile(r"[$€£]|\d{2,3}k\b|per (hour|month|year)", re.IGNORECASE)
ROLE = re.compile(
    r"engineer|developer|swe|scientist|manager|designer|architect", re.IGNORECASE
)


def classify(segments: list[str]) -> dict:
    out: dict[str, str | None] = {
        "title": None,
        "location": None,
        "employment": None,
        "compensation": None,
    }

    for s in segments[1:]:
        s = s.strip()

        if not s:
            continue

        if out["compensation"] is None and SALARY.search(s):
            out["compensation"] = s
        elif out["title"] is None and ROLE.search(s):
            out["title"] = s
        elif out["employment"] is None and EMPLOYMENT.search(s):
            out["employment"] = s
        elif out["location"] is None:
            out["location"] = s

    return out


def _header_segments(raw: str) -> list[str]:
    first_line = raw.split("<p>", 1)[0]
    text = BeautifulSoup(first_line, "lxml").get_text("")

    return [s.strip() for s in text.split("|")]


class HackernewsScraper:
    source = "hackernews"
    label = "hackernews"

    async def _get_story_id(self, client: httpx.AsyncClient) -> str:
        response = await client.get(
            LATEST_THREAD_URL,
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )

        response.raise_for_status()

        for hit in response.json()["hits"]:
            if "who is hiring" in hit["title"].lower():
                return hit["objectID"]

        raise ValueError("Could not find latest 'Who is Hiring' thread on Hacker News")

    @retry(
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=1, max=10),
        reraise=True,
    )
    async def _get_board(self, client: httpx.AsyncClient) -> httpx.Response:
        story_id = await self._get_story_id(client)
        response = await client.get(
            COMMENTS_URL.format(story_id=story_id),
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            timeout=10,
        )

        response.raise_for_status()

        return response

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        response = await self._get_board(client)
        postings: list[JobPosting] = []

        for p in response.json()["hits"]:
            if p.get("parent_id") != p.get("story_id"):
                continue

            raw = p["comment_text"]

            if not raw:
                continue

            segments = _header_segments(raw)
            parsed = classify(segments)
            company = segments[0] or p["author"]
            description = clean_description(raw)

            postings.append(
                JobPosting(
                    posting_id=p["objectID"],
                    source=self.source,
                    company=company,
                    title=parsed["title"] or f"{company} (see description)",
                    job_url=f"https://news.ycombinator.com/item?id={p['objectID']}",
                    description=description,
                    compensation=parsed["compensation"],
                    location=parsed["location"],
                    remote=bool(WORKPLACE.search(description or "")),
                )
            )

        return postings
