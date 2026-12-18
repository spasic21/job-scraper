import json
from pathlib import Path

import httpx
import pytest

from job_scraper.scrapers.dice import (
    DiceScraper,
    _job_list,
    _job_posting_ld,
    _with_page,
)
from job_scraper.scrapers.hackernews import (
    SALARY,
    _header_segments,
    _is_seeker_post,
    classify,
)
from job_scraper.scrapers.utility import (
    clean_description,
    clean_location,
    extract_stack,
    format_salary,
    is_remote,
    is_retryable,
    to_utc_iso,
)
from job_scraper.scrapers.workday import parse_workday_url

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture_text(name: str, url_part: str) -> str:
    entries = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return next(e["text"] for e in entries if url_part in e["url"])


# --- utility.clean_description -------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<p>Hello&nbsp;world</p>", "Hello world"),
        # Greenhouse sends its HTML escaped
        ("&lt;p&gt;Escaped &amp;amp; twice&lt;/p&gt;", "Escaped & twice"),
        (
            "<ul><li>One</li><li><strong>Two</strong> more</li></ul>",
            "• One\n\n• Two more",
        ),
        ("Line one<br>Line two", "Line one\nLine two"),
        ("<p>A</p>\n\n\n<p>B</p>", "A\n\nB"),
        ("<div>  lots   of\n\n spaces </div>", "lots of spaces"),
        ("Plain text", "Plain text"),
    ],
)
def test_clean_description(raw, expected):
    assert clean_description(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "<p></p>", "<div> </div>"])
def test_clean_description_empty(raw):
    assert clean_description(raw) is None


# --- utility: small helpers ----------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-01-02T03:04:05Z", "2026-01-02T03:04:05+00:00"),
        ("2026-01-02T03:04:05+02:00", "2026-01-02T01:04:05+00:00"),
        ("2026-01-02", "2026-01-02T00:00:00+00:00"),  # date only: midnight UTC
        (1700000000, "2023-11-14T22:13:20+00:00"),  # epoch seconds
        (1700000000000, "2023-11-14T22:13:20+00:00"),  # epoch milliseconds
        ("not a date", None),
        ("", None),
        (None, None),
    ],
)
def test_to_utc_iso(value, expected):
    assert to_utc_iso(value) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Java and JavaScript with Spring Boot",
            ["Java", "Spring Boot", "Spring", "JavaScript"],
        ),
        # Whole words only: JavaScript isn't Java, "reactive" isn't React
        ("JavaScript only", ["JavaScript"]),
        ("reactive python, FASTAPI", ["Python", "FastAPI"]),
        ("", []),
        (None, []),
    ],
)
def test_extract_stack(text, expected):
    assert extract_stack(text) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Berlin ", "Berlin"),
        ("N/A", None),
        ("none", None),
        ("-", None),
        ("  ", None),
        (None, None),
    ],
)
def test_clean_location(raw, expected):
    assert clean_location(raw) == expected


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (100000, 150000, "$100,000 - $150,000"),
        (0, 0, None),  # RemoteOK's "no salary"
        (None, 150000, None),
        (100000, None, None),
    ],
)
def test_format_salary(low, high, expected):
    assert format_salary(low, high) == expected


def test_is_remote():
    assert is_remote("Remote - US") is True
    assert is_remote("Berlin") is False
    assert is_remote(None) is None


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.com")
    return httpx.HTTPStatusError(
        "error", request=request, response=httpx.Response(status, request=request)
    )


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (httpx.ConnectError("down"), True),
        (httpx.ReadTimeout("slow"), True),
        (_status_error(429), True),
        (_status_error(503), True),
        (_status_error(404), False),
        (_status_error(403), False),
        (ValueError("bad json"), False),
    ],
)
def test_is_retryable(exc, expected):
    assert is_retryable(exc) is expected


# --- hackernews ------------------------------------------------------------------


def test_header_segments_reads_only_the_first_line():
    raw = 'Acme &amp; Co | <a href="https://x.io">x.io</a> | Senior Engineer<p>Body | not header</p>'

    assert _header_segments(raw) == ["Acme & Co", "x.io", "Senior Engineer"]


def test_header_segments_stops_at_br():
    assert _header_segments("Acme | Engineer<br>Body | text") == ["Acme", "Engineer"]


def test_header_segments_blanks_body_text_run_on_from_the_header():
    # No break after the header: the last segment is the company blurb.
    raw = (
        "Distru | AI Product Manager | Remote | Full-Time Distru is transforming "
        "into an AI Native ERP. $3.5B in annual GMV flows through our platform."
    )

    assert _header_segments(raw) == ["Distru", "AI Product Manager", "Remote", ""]


def test_header_segments_blanks_a_long_company_slot():
    # A comment with no pipes and no breaks: the whole text isn't a company.
    raw = "Location: Abuja, Nigeria Remote: yes Willing to relocate: yes " * 2

    assert _header_segments(raw) == [""]


@pytest.mark.parametrize(
    "text", ["$150k", "$120,000", "€80k-100k", "$60/hr", "150k", "$200K + equity"]
)
def test_salary_matches_salaries(text):
    assert SALARY.search(text)


@pytest.mark.parametrize("text", ["$3.5B ARR", "raised $10M", "Series B", "$5"])
def test_salary_ignores_other_money(text):
    assert not SALARY.search(text)


def test_is_seeker_post_detects_the_hire_me_template():
    text = (
        "Location: Abuja, Nigeria Remote: yes Willing to relocate: yes "
        "Role: Associate or Junior Product Manager"
    )

    assert _is_seeker_post(text)
    assert _is_seeker_post("Location: Berlin\nRésumé/CV: https://x.io/cv.pdf")


def test_is_seeker_post_allows_hiring_posts_with_labels():
    text = "Acme | Engineer\nLocation: NYC\nRemote: yes\nEmail: jobs@acme.io"

    assert not _is_seeker_post(text)


def test_classify_assigns_each_segment():
    assert classify(["Acme", "Senior Engineer", "Berlin", "Full-time", "$150k"]) == {
        "title": "Senior Engineer",
        "location": "Berlin",
        "employment": "Full-time",
        "compensation": "$150k",
    }


def test_classify_skips_company_and_blanks():
    assert classify(["Acme", "", "REMOTE", "Contract"]) == {
        "title": None,
        "location": "REMOTE",
        "employment": "Contract",
        "compensation": None,
    }


def test_classify_joins_several_roles_into_the_title():
    # #18: the second role used to land in location.
    out = classify(["Acme", "Backend Engineer", "Frontend Developer", "NYC"])

    assert out["title"] == "Backend Engineer, Frontend Developer"
    assert out["location"] == "NYC"


def test_classify_extra_role_after_other_fields():
    out = classify(["Acme", "Data Scientist", "Remote", "$120k", "ML Engineer"])

    assert out == {
        "title": "Data Scientist, ML Engineer",
        "location": "Remote",
        "employment": None,
        "compensation": "$120k",
    }


# --- workday.parse_workday_url ---------------------------------------------------


def test_parse_workday_url():
    config = parse_workday_url(
        "https://acme.wd5.myworkdayjobs.com/en-US/careers?q=python&locations=a&locations=b"
    )

    assert config is not None
    assert (config.tenant, config.shard, config.site) == ("acme", "wd5", "careers")
    assert config.search == "python"
    assert config.facets == {"locations": ["a", "b"]}


def test_parse_workday_url_without_locale_or_query():
    config = parse_workday_url("https://acme.wd1.myworkdayjobs.com/External")

    assert config is not None
    assert config.site == "External"
    assert config.search == ""
    assert config.facets == {}


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/careers",
        "https://acme.myworkdayjobs.com/careers",  # no wdN shard
        "https://acme.wd5.myworkdayjobs.com/",  # no site
        "https://acme.wd5.myworkdayjobs.com/en-US",  # locale only
    ],
)
def test_parse_workday_url_rejects(url):
    assert parse_workday_url(url) is None


# --- dice ------------------------------------------------------------------------


def test_with_page_adds_or_replaces_page():
    assert _with_page("https://www.dice.com/jobs?filters.x=1", 3) == (
        "https://www.dice.com/jobs?filters.x=1&page=3"
    )
    assert _with_page("https://www.dice.com/jobs?page=1&filters.x=1", 2) == (
        "https://www.dice.com/jobs?page=2&filters.x=1"
    )


def _next_push(chunk: str) -> str:
    return f"<script>self.__next_f.push({json.dumps([1, chunk])})</script>"


def test_job_list_joins_payload_chunks():
    payload = '{"other":1,"jobList":{"data":[{"guid":"g1"}],"meta":{"pageCount":4}}}'
    half = len(payload) // 2
    html = (
        _next_push(payload[:half])
        + "<script>unrelated()</script>"
        + _next_push(payload[half:])
    )

    assert _job_list(html) == {"data": [{"guid": "g1"}], "meta": {"pageCount": 4}}


def test_job_list_missing():
    assert (
        _job_list('<html><script>self.__next_f.push([1,"no list"])</script></html>')
        is None
    )


def test_job_list_on_real_search_page():
    job_list = _job_list(_fixture_text("dice", "/jobs/q-"))

    assert job_list is not None
    assert len(job_list["data"]) == 20
    assert {"guid", "title", "detailsPageUrl", "companyName"} <= set(
        job_list["data"][0]
    )
    assert job_list["meta"]["pageCount"] >= 1


def _ld(data) -> str:
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


@pytest.mark.parametrize(
    "html",
    [
        _ld({"@type": "JobPosting", "title": "Dev"}),
        _ld([{"@type": "Organization"}, {"@type": "JobPosting", "title": "Dev"}]),
        _ld(
            {"@graph": [{"@type": "WebPage"}, {"@type": "JobPosting", "title": "Dev"}]}
        ),
        # An invalid block before the real one is skipped
        '<script type="application/ld+json">{not json</script>'
        + _ld({"@type": "JobPosting", "title": "Dev"}),
    ],
)
def test_job_posting_ld_shapes(html):
    assert _job_posting_ld(html)["title"] == "Dev"


def test_job_posting_ld_missing():
    assert _job_posting_ld(_ld({"@type": "Organization"})) is None


def test_job_posting_ld_on_real_detail_page():
    ld = _job_posting_ld(_fixture_text("dice", "/job-detail/e3dc34b1"))

    assert ld is not None
    assert (
        ld["title"] == "Technical Software Engineering Manager (Java/Spring Boot/AWS)"
    )
    assert "<" in ld["description"]  # still HTML; _to_posting cleans it


@pytest.mark.parametrize(
    "url",
    [
        "https://www.dice.com/jobs",
        "https://www.dice.com/jobs/q-java-jobs",
        "https://www.dice.com/jobs/q-java-engineer-jobs?filters.postedDate=SEVEN",
    ],
)
def test_dice_accepts_robots_allowed_urls(url):
    DiceScraper([url])


@pytest.mark.parametrize(
    "url",
    [
        "https://www.dice.com/jobs?q=java",  # robots.txt disallows ?q=
        "https://www.dice.com/jobs?q=",
        "https://www.dice.com/jobs/q-java-jobs?q=python",
        "https://www.dice.com/job-detail/abc",
        "https://www.dice.com/apply-redirect",
    ],
)
def test_dice_rejects_disallowed_urls(url):
    with pytest.raises(ValueError, match="robots.txt"):
        DiceScraper([url])
