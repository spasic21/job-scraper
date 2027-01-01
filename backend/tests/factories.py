from job_scraper.models import ExtractedPosting


def make_extraction(**overrides) -> ExtractedPosting:
    """An ExtractedPosting with nothing stated except `overrides`. The model has
    no defaults on purpose, so tests get them here."""

    fields = {
        "is_job_posting": True,
        "company": None,
        "title": None,
        "location": None,
        "employment": None,
        "compensation": None,
        "stack": [],
        "remote": None,
    }

    return ExtractedPosting(**{**fields, **overrides})
