import re

import httpx
from bs4 import BeautifulSoup

from job_scraper.models import JobPosting
from job_scraper.scrapers.base import BaseScraper, get_json
from job_scraper.scrapers.utility import clean_description, extract_stack

LATEST_THREAD_URL = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5"
# The items endpoint returns the whole comment tree in one response. The search
# endpoint can't be used here: Algolia caps it at 1000 hits per query (pages past
# that come back empty), which truncates busy threads.
THREAD_URL = "https://hn.algolia.com/api/v1/items/{story_id}"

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
        elif ROLE.search(s):
            # Headers often list several roles; keep them all in the title so
            # title searches find each one, rather than letting the second fall
            # through to location.
            out["title"] = s if out["title"] is None else f"{out['title']}, {s}"
        elif out["employment"] is None and EMPLOYMENT.search(s):
            out["employment"] = s
        elif out["location"] is None:
            out["location"] = s

    return out


def _header_segments(raw: str) -> list[str]:
    first_line = raw.split("<p>", 1)[0]
    text = BeautifulSoup(first_line, "lxml").get_text("")

    return [s.strip() for s in text.split("|")]


HEADERS = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}


class HackernewsScraper(BaseScraper):
    source = "hackernews"
    # The items endpoint returns the whole thread or fails, never part of it.
    # A smaller result is a new month's thread, so close last month's at once.
    min_close_ratio = 0.0

    async def _get_story_id(self, client: httpx.AsyncClient) -> str:
        data = await get_json(client, LATEST_THREAD_URL, headers=HEADERS, timeout=10)

        for hit in data["hits"]:
            if "who is hiring" in hit["title"].lower():
                return hit["objectID"]

        raise ValueError("Could not find latest 'Who is Hiring' thread on Hacker News")

    async def fetch(self, client: httpx.AsyncClient) -> list[JobPosting]:
        story_id = await self._get_story_id(client)
        # A busy thread is ~1.5 MB.
        thread = await get_json(
            client, THREAD_URL.format(story_id=story_id), headers=HEADERS, timeout=30
        )
        postings: list[JobPosting] = []

        # Top-level comments are the job posts; replies are nested in their
        # own "children" and skipped.
        for p in thread["children"]:
            raw = p.get("text")

            # Deleted or flagged comments have no text.
            if not raw:
                continue

            # Same id string the search endpoint returned as objectID, so
            # existing rows keep matching.
            posting_id = str(p["id"])

            segments = _header_segments(raw)
            parsed = classify(segments)
            company = segments[0] or p["author"]
            description = clean_description(raw)

            postings.append(
                JobPosting(
                    posting_id=posting_id,
                    source=self.source,
                    company=company,
                    title=parsed["title"] or f"{company} (see description)",
                    job_url=f"https://news.ycombinator.com/item?id={posting_id}",
                    description=description,
                    compensation=parsed["compensation"],
                    location=parsed["location"],
                    # Same keyword match as the other scrapers, so the UI's
                    # stack filter works even when LLM extraction adds none.
                    stack=extract_stack(description),
                    remote=bool(WORKPLACE.search(description or "")),
                )
            )

        return postings
