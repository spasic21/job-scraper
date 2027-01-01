from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field


def is_http_url(value: str) -> bool:
    """True for absolute http(s) URLs. Scraped links are rendered as <a href>,
    so anything else (javascript:, data:, relative paths) must not get through."""

    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return False

    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


def _require_http_url(value: str) -> str:
    if not is_http_url(value):
        raise ValueError("must be an absolute http(s) URL")

    return value.strip()


def _http_url_or_none(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip() if is_http_url(value) else None

    return value


# job_url is required, so a bad one fails validation; apply_url is optional and
# a bad one is dropped (the UI falls back to job_url).
HttpUrlStr = Annotated[str, AfterValidator(_require_http_url)]
OptionalHttpUrlStr = Annotated[str | None, BeforeValidator(_http_url_or_none)]


# List view model to represent the data used when displaying job postings in a list view
class JobPostingCard(BaseModel):
    posting_id: str
    source: str
    company: str
    title: str
    job_url: HttpUrlStr
    location: str | None = None
    compensation: str | None = None
    remote: bool | None = None
    stack: list[str] = []
    applied: bool = False
    applied_at: str | None = None
    first_seen: str | None = None
    posted_at: str | None = None


# Model to represent the data used when scraping job boards
class JobPosting(JobPostingCard):
    description: str | None = None
    workplace_type: str | None = None
    apply_url: OptionalHttpUrlStr = None


# Model to represent the extracted posting data extracted with an llm.
# No defaults: small models skip fields the schema doesn't mark as required.
class ExtractedPosting(BaseModel):
    is_job_posting: bool = Field(
        description="True if a company or person is offering a role, otherwise false"
    )
    company: str | None = Field(description="Hiring company name, null if not stated")
    title: str | None = Field(description="Job title, null if not stated")
    location: str | None = Field(
        description="Job location as written, null if not stated"
    )
    employment: str | None = Field(
        description="Employment type, e.g. 'full-time' or 'contract', null if not stated"
    )
    compensation: str | None = Field(
        description="Pay as written, including equity, null if not stated"
    )
    stack: list[str] = Field(
        description="Technology names mentioned: languages, frameworks, databases. Empty list if none."
    )
    remote: bool | None = Field(
        description="True if remote work is offered, false if not, null if not stated"
    )


# Model to represent the llm-generated digest of a posting's description
class JobDigest(BaseModel):
    summary: str = Field(
        description="Two plain sentences: what this engineer will build day to day, and for whom. No marketing language or mission statements."
    )
    responsibilities: list[str] = Field(
        description="Concrete duties, one short phrase each"
    )
    required: list[str] = Field(
        description="Hard requirements stated in the posting, one short phrase each"
    )
    nice_to_have: list[str] = Field(
        description="Bonus or preferred qualifications. Include optional items even when they appear inside a must-have bullet. One short phrase each"
    )
    compensation: str | None = Field(
        description="Pay as written, e.g. '$120,000-$150,000' or '$60/hour' or '$120,000-$150,000 + equity', including equity or bonus if stated. Look in compensation, salary, and benefits sections. Null if not stated."
    )
    work_arrangement: str | None = Field(
        description="Remote/hybrid/onsite, location or timezone restrictions, and travel requirements, null if absent"
    )
    eligibility: str | None = Field(
        description="Legal restrictions on WHO may be hired: citizenship, work authorization, visa "
        "sponsorship, U.S. person / export control, or security clearance. Do NOT include drug "
        "screening, background checks, degrees, or experience. Most postings state none: return null.",
    )


# Model to represent the detail view of a job posting plus the generated digest
class JobPostingDetail(JobPosting):
    digest: JobDigest | None = None


class OutreachEmail(BaseModel):
    subject_line: str = Field(description="A specific subject line for this role")
    email_body: str = Field(description="The full email text")
    application_steps: list[str] = Field(
        description="Application instructions or directives from the posting for the candidate to handle manually. Empty list if none."
    )
    unmatched_requirements: list[str] = Field(
        description="Job requirements the resume does not support. Empty list if all are covered."
    )


class CoverLetter(BaseModel):
    body: str = Field(
        description="The full cover letter text, greeting through sign-off"
    )
    application_steps: list[str] = Field(
        description="Application instructions or questions from the posting for the candidate to handle manually. Empty list if none."
    )
    unmatched_requirements: list[str] = Field(
        description="Job requirements the resume does not support. Empty list if all are covered."
    )


class ScrapeStarted(BaseModel):
    status: str


class ScrapeSummary(BaseModel):
    # Postings found per scraper label; -1 means that scraper failed.
    scraped: dict[str, int]
    new_postings: int
    started: str
    closed: int


class AppliedUpdate(BaseModel):
    applied: bool


class AppliedState(BaseModel):
    source: str
    posting_id: str
    applied: bool
