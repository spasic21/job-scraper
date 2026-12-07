from pydantic import BaseModel, Field


# List view model to represent the data used when displaying job postings in a list view
class JobPostingCard(BaseModel):
    posting_id: str
    source: str
    company: str
    title: str
    job_url: str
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
    apply_url: str | None = None


# Model to represent the extracted posting data extracted with an llm
class ExtractedPosting(BaseModel):
    is_job_posting: bool | None = True
    company: str | None = None
    title: str | None = None
    location: str | None = None
    employment: str | None = None
    compensation: str | None = None
    stack: list[str] = []
    remote: bool | None = None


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
    subject_line: str
    email_body: str
    application_steps: list[str] = []
    unmatched_requirements: list[str] = []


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
