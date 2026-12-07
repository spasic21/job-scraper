import html
import re
from datetime import UTC, datetime

import httpx
from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

PLACEHOLDER_LOCATIONS = {"n/a", "na", "none", "-", ""}

TECHNOLOGIES = [
    "Java",
    "Spring Boot",
    "Spring",
    "JavaScript",
    "React",
    "Python",
    "FastAPI",
]

BLOCK_TAGS = [
    "p",
    "div",
    "section",
    "article",
    "ul",
    "ol",
    "li",
    "tr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "blockquote",
    "pre",
]

_PATTERNS = {t: re.compile(rf"\b{re.escape(t)}\b", re.IGNORECASE) for t in TECHNOLOGIES}


def clean_description(raw: str | None) -> str | None:
    if not raw:
        return None

    soup = BeautifulSoup(html.unescape(raw), "lxml")

    for node in soup.find_all(string=True):
        node.replace_with(re.sub(r"\s+", " ", node))

    for br in soup.find_all("br"):
        br.replace_with("\n")

    for li in soup.find_all("li"):
        if not isinstance(li, Tag):
            continue

        first = li.find(string=lambda s: bool(s and s.strip()))

        if isinstance(first, NavigableString):
            first.replace_with("• " + first.lstrip())

    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")

    text = soup.get_text("")
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip() or None


def clean_location(raw: str | None) -> str | None:
    if not raw:
        return None

    cleaned = raw.strip()

    return None if cleaned.lower() in PLACEHOLDER_LOCATIONS else cleaned


def is_remote(location: str | None) -> bool | None:
    if not location:
        return None

    return "remote" in location.lower()


def format_salary(low: int | None, high: int | None) -> str | None:
    if low is None or high is None:
        return None

    return f"${low:,} - ${high:,}"


def extract_stack(text: str | None) -> list[str]:
    if not text:
        return []

    return [t for t, p in _PATTERNS.items() if p.search(text)]


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True

    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code

        return status == 429 or status >= 500

    return False


# Normalize ISO strings, date-only strings, and epoch seconds/milliseconds to UTC ISO-8601.
def to_utc_iso(value: str | float | None) -> str | None:
    if value is None or value == "":
        return None

    try:
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 1e11 else value
            dt = datetime.fromtimestamp(seconds, tz=UTC)
        else:
            dt = datetime.fromisoformat(value)

            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)

        return dt.astimezone(UTC).isoformat()
    except (ValueError, OverflowError, OSError):
        return None
