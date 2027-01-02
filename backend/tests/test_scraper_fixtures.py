"""Each scraper's fetch() run against real responses saved in tests/fixtures/.

These catch format changes on the job sites: when a site changes, re-record its
fixture with tests/fixtures/record.py and re-check the expected values here.
"""

import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest

from job_scraper.models import JobPosting, is_http_url
from job_scraper.scrapers import dice, workday
from job_scraper.scrapers.ashby import AshbyScraper
from job_scraper.scrapers.dice import DiceScraper
from job_scraper.scrapers.greenhouse import GreenhouseScraper
from job_scraper.scrapers.hackernews import HackernewsScraper
from job_scraper.scrapers.lever import LeverScraper
from job_scraper.scrapers.peraton import PeratonScraper
from job_scraper.scrapers.remoteok import RemoteOkScraper
from job_scraper.scrapers.utility import extract_stack
from job_scraper.scrapers.workable import WorkableScraper
from job_scraper.scrapers.workday import WorkdayScraper, parse_workday_url

FIXTURES = Path(__file__).parent / "fixtures"
DICE_SEARCH_URL = (
    "https://www.dice.com/jobs/q-java-engineer-jobs"
    "?filters.postedDate=SEVEN&filters.workplaceTypes=Remote"
)
HTML_TAG = re.compile(r"</?(p|div|span|br|li|ul|ol|strong|em|h\d|a)\b", re.IGNORECASE)


def _replay(name: str, missing_status: int | None = None) -> httpx.MockTransport:
    """Serve the recorded responses. Unrecorded requests fail the test, unless
    `missing_status` is given (used for Dice detail pages that weren't saved)."""

    entries = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None

        for e in entries:
            if (
                e["method"] == request.method
                and e["url"] == str(request.url)
                and e.get("request_json") == body
            ):
                if "json" in e:
                    return httpx.Response(e["status"], json=e["json"])
                return httpx.Response(
                    e["status"],
                    text=e["text"],
                    headers={"content-type": e["content_type"]},
                )

        if missing_status is not None:
            return httpx.Response(missing_status)

        raise AssertionError(f"Unrecorded request: {request.method} {request.url}")

    return httpx.MockTransport(handler)


def _fetch(scraper, name: str, **kwargs) -> list[JobPosting]:
    async def run():
        async with httpx.AsyncClient(transport=_replay(name, **kwargs)) as client:
            return await scraper.fetch(client)

    return asyncio.run(run())


def _check_common(postings: list[JobPosting], source: str) -> None:
    assert postings
    assert len({p.posting_id for p in postings}) == len(postings)

    for p in postings:
        assert p.source == source
        assert p.title.strip()
        assert p.company.strip()
        assert is_http_url(p.job_url)
        assert p.apply_url is None or is_http_url(p.apply_url)

        if p.description:
            # Cleaned to plain text: no tags or entities left over.
            assert not HTML_TAG.search(p.description), p.description[:200]
            assert "&amp;" not in p.description and "&nbsp;" not in p.description


@pytest.fixture(autouse=True)
def _no_delays(monkeypatch):
    monkeypatch.setattr(workday, "REQUEST_DELAY", 0)
    monkeypatch.setattr(dice, "MAX_PAGES", 1)


def _by_id(postings: list[JobPosting], posting_id: str) -> JobPosting:
    return next(p for p in postings if p.posting_id == posting_id)


def test_ashby():
    postings = _fetch(AshbyScraper("notion"), "ashby")
    _check_common(postings, "ashby")

    p = _by_id(postings, "939da8ac-3f55-4e23-8b13-ed4867a8f4e0")
    assert len(postings) == 3
    assert p.title == "Head of Global Security Assurance"
    assert p.company == "notion"
    assert p.location == "San Francisco, California"
    assert p.workplace_type == "Hybrid"
    assert p.remote is False
    assert p.posted_at == "2026-11-25T20:53:40.125000+00:00"
    assert p.apply_url == f"{p.job_url}/application"
    assert p.description.startswith("Who We Are\n\nNotion is")


def test_greenhouse():
    postings = _fetch(GreenhouseScraper("stripe"), "greenhouse")
    _check_common(postings, "greenhouse")

    p = _by_id(postings, "8332467")
    assert len(postings) == 3
    assert p.title == "Account Executive, AI Sales"
    assert p.job_url == "https://stripe.com/jobs/search?gh_jid=8332467"
    assert p.location == "San Francisco, CA"
    assert p.remote is False
    assert p.posted_at == "2026-11-06T15:32:55+00:00"
    assert p.description.startswith("Who we are\n\nAbout Stripe")


def test_lever():
    postings = _fetch(LeverScraper("loftorbital"), "lever")
    _check_common(postings, "lever")

    p = _by_id(postings, "32d8cdf4-b549-45d0-932d-ced14021f5dd")
    assert len(postings) == 3
    assert p.title == "Backend Engineer - Mission Experiences"
    assert p.location == "Toulouse, Occitanie"
    assert p.workplace_type == "onsite"
    assert p.posted_at == "2026-11-24T09:52:39.713000+00:00"
    assert p.apply_url == f"{p.job_url}/apply"
    assert "Python" in p.stack
    # salaryRange min/max
    assert sorted(filter(None, (q.compensation for q in postings))) == [
        "$140,000 - $190,000",
        "$150,000 - $195,000",
    ]


def test_remoteok():
    postings = _fetch(RemoteOkScraper(), "remoteok")
    _check_common(postings, "remoteok")

    # The legal notice (element 0) is skipped.
    assert len(postings) == 3
    p = _by_id(postings, "1139070")
    assert p.company == "GitLab"
    assert p.title == "Strategic Account Executive, France"
    assert p.location == "Europe"
    assert p.remote is True
    # salary_min/max of 0 mean "not given", not "$0 - $0".
    assert p.compensation is None
    assert [q.compensation for q in postings if q.compensation] == [
        "$60,000 - $130,000"
    ]


def test_hackernews():
    postings = _fetch(HackernewsScraper(), "hackernews")
    _check_common(postings, "hackernews")

    # 3 top-level posts; the fixture keeps one reply, which must be skipped.
    assert len(postings) == 3
    p = _by_id(postings, "50716612")
    assert p.company == "Tasig"
    assert p.title == "Founding engineer, as an owner"
    assert p.location == "REMOTE (US; East Coast time preferred)"
    assert p.remote is True
    assert p.job_url == "https://news.ycombinator.com/item?id=50716612"
    # The stack comes from the same keyword match as the other scrapers.
    for q in postings:
        assert q.stack == extract_stack(q.description)
    # No role-like segment in the header: falls back to the company name.
    assert "Shepherd (Series B) (see description)" in {q.title for q in postings}


def test_workable_filters_and_department():
    scraper = WorkableScraper(
        "17tsv5sXUtzSroRNNjzQs4", "ottimate", {"departments": ["R&D"]}
    )
    postings = _fetch(scraper, "workable")
    _check_common(postings, "workable")

    # Of 25 listings (two pages), only one is remote, in the US and in R&D. The
    # API's field is "department" (singular); reading "departments" dropped
    # everything.
    assert len(postings) == 1
    p = postings[0]
    assert p.posting_id == "ottimate_11dd2c37-363d-408d-a2e3-808099e95d08"
    assert p.title == "Director, Product Management"
    assert p.location == "Remote, United States"
    assert p.remote is True
    assert p.description.startswith("Reports to:")
    assert p.posted_at == "2026-09-14T17:23:29.005000+00:00"


def test_workable_follows_next_page_token():
    scraper = WorkableScraper("17tsv5sXUtzSroRNNjzQs4", "ottimate")

    async def run():
        async with httpx.AsyncClient(transport=_replay("workable")) as client:
            return await scraper._list_jobs(client)

    jobs = asyncio.run(run())

    # Page 1 has 20 jobs and a nextPageToken; page 2 (?pageToken=...) has the
    # last 5 and no token. totalSize is 25.
    assert len(jobs) == 25
    assert len({j["id"] for j in jobs}) == 25


def test_workday():
    config = parse_workday_url(
        "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
        "?locationHierarchy2=0c3f5f117e9a0101f63dc469c3010000"
        "&locationHierarchy1=2fcb99c455831013ea52fb338f2932d8"
        "&jobFamilyGroup=0c40f6bd1d8f10ae43ffaefd46dc7e78"
        "&jobFamilyGroup=0c40f6bd1d8f10ae43ffbd1459047e84"
    )
    scraper = WorkdayScraper(config)
    postings = _fetch(scraper, "workday")
    _check_common(postings, "workday")

    # Two of the three searches have "total": 0, which is a complete result.
    assert scraper.complete is True

    assert len(postings) == 2
    p = _by_id(
        postings,
        "nvidia_Senior-Systems-Software-Engineer---Accelerated-Spark-Applications_JR2028114",
    )
    assert (
        p.title == "Senior Systems Software Engineer - Accelerated Spark Applications"
    )
    # Location + additionalLocations from the detail page
    assert p.location == "US, IL, Champaign; US, IL, Remote; US, CA, Santa Clara"
    assert p.remote is True
    assert p.apply_url == f"{p.job_url}/apply"
    assert {"Java", "Python"} <= set(p.stack)
    assert p.description.startswith("NVIDIA has been transforming")
    # startDate from the detail page; the listing only says "Posted 22 Days Ago"
    assert p.posted_at == "2026-11-25T00:00:00+00:00"


def test_dice():
    scraper = DiceScraper([DICE_SEARCH_URL])
    # Only the first 3 detail pages were saved; the rest answer 404 and the
    # scraper keeps those postings without a description.
    postings = _fetch(scraper, "dice", missing_status=404)
    _check_common(postings, "dice")

    assert len(postings) == 20
    assert sum(bool(p.description) for p in postings) == 3
    p = _by_id(postings, "dice_e3dc34b1-e46a-4e5c-ae8e-bde29f79cc54")
    assert p.title == "Technical Software Engineering Manager (Java/Spring Boot/AWS)"
    assert p.company == "Yoh - A Day & Zimmerman Company"
    assert p.location == "Remote (Addison, Texas, USA)"
    assert p.remote is True
    assert p.compensation == "USD180000 per annum"
    assert p.posted_at == "2026-12-17T19:50:27+00:00"
    assert p.apply_url is None  # robots.txt disallows /apply-redirect
    assert len(p.description) > 1000


def test_peraton():
    scraper = PeratonScraper("0sfa93uvoi81xr4ep-1.a1.typesense.net", "test-key")
    postings = _fetch(scraper, "peraton")
    _check_common(postings, "peraton")

    assert len(postings) == 3
    p = _by_id(postings, "peraton_16310")
    assert p.title == "IAM Software Engineer"
    assert p.location == "Remote, United States"
    assert p.compensation == "$66,000 - $106,000"
    assert p.remote is True
    assert {"Java", "Spring Boot"} <= set(p.stack)
    assert p.description.startswith("Clearance:")
