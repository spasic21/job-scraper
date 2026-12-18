import asyncio

import pytest
from pydantic import ValidationError

from job_scraper.models import JobPosting, JobPostingCard
from job_scraper.scrapers.dice import DiceScraper, _is_dice_url
from job_scraper.scrapers.utility import add_posting

BAD_URLS = [
    "javascript:alert(1)",
    "JavaScript:alert(1)",
    " javascript:alert(1)",
    "java\tscript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "/jobs/123",
    "//evil.example/job",
    "https://",
    "",
]


def _posting(**overrides):
    fields = {
        "posting_id": "1",
        "source": "test",
        "company": "Acme",
        "title": "Engineer",
        "job_url": "https://example.com/jobs/1",
    }
    return {**fields, **overrides}


@pytest.mark.parametrize(
    "url", ["https://example.com/jobs/1", "http://example.com/a?b=c"]
)
def test_job_url_accepts_http(url):
    assert JobPosting(**_posting(job_url=url)).job_url == url


def test_job_url_is_stripped():
    assert JobPosting(**_posting(job_url="  https://example.com/x \n")).job_url == (
        "https://example.com/x"
    )


@pytest.mark.parametrize("url", BAD_URLS)
def test_job_url_rejects_other_schemes(url):
    with pytest.raises(ValidationError):
        JobPosting(**_posting(job_url=url))


@pytest.mark.parametrize("url", BAD_URLS)
def test_apply_url_is_blanked_not_rejected(url):
    assert JobPosting(**_posting(apply_url=url)).apply_url is None


def test_card_model_validates_job_url_too():
    # The list endpoint builds cards from DB rows, so old bad data can't reach the UI.
    with pytest.raises(ValidationError):
        JobPostingCard(**_posting(job_url="javascript:alert(1)"))


def test_add_posting_skips_bad_job_url():
    postings: list[JobPosting] = []

    add_posting(postings, "test", **_posting(job_url="javascript:alert(1)"))
    add_posting(postings, "test", **_posting(posting_id="2"))

    assert [p.posting_id for p in postings] == ["2"]


def test_add_posting_still_raises_on_other_errors():
    with pytest.raises(ValidationError):
        add_posting([], "test", **_posting(title=None))

    # Bad job_url together with another error: still raises.
    with pytest.raises(ValidationError):
        add_posting([], "test", **_posting(job_url="javascript:x", title=None))


@pytest.mark.parametrize(
    "url",
    [
        "https://www.dice.com/job-detail/abc",
        "https://dice.com/job-detail/abc",
        "HTTPS://WWW.DICE.COM/job-detail/abc",
    ],
)
def test_is_dice_url_accepts_dice(url):
    assert _is_dice_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://www.dice.com/job-detail/abc",
        "https://localhost:11434/api/tags",
        "https://127.0.0.1/",
        "https://evildice.com/x",
        "https://dice.com.evil.example/x",
        "https://www.dice.com@evil.example/x",
        "javascript:alert(1)",
        "/job-detail/abc",
        None,
        123,
    ],
)
def test_is_dice_url_rejects_others(url):
    assert not _is_dice_url(url)


def test_dice_list_drops_cards_not_on_dice():
    scraper = DiceScraper(["https://www.dice.com/jobs"])

    async def search_page(client, url, page):
        return {
            "data": [
                {
                    "guid": "good",
                    "title": "Python Developer",
                    "detailsPageUrl": "https://www.dice.com/job-detail/good",
                },
                {
                    "guid": "bad",
                    "title": "Python Developer",
                    "detailsPageUrl": "http://localhost:11434/api/tags",
                },
            ],
            "meta": {"pageCount": 1},
        }

    scraper._search_page = search_page

    cards = asyncio.run(scraper._list(None))

    assert [c["guid"] for c in cards] == ["good"]
