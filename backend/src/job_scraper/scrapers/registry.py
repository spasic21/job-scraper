import logging
from pathlib import Path

import yaml

from job_scraper.config import Settings, get_settings
from job_scraper.scrapers.ashby import AshbyScraper
from job_scraper.scrapers.base import Scraper
from job_scraper.scrapers.dice import DiceScraper
from job_scraper.scrapers.greenhouse import GreenhouseScraper
from job_scraper.scrapers.hackernews import HackernewsScraper
from job_scraper.scrapers.lever import LeverScraper
from job_scraper.scrapers.peraton import PeratonScraper
from job_scraper.scrapers.remoteok import RemoteOkScraper
from job_scraper.scrapers.workable import WorkableScraper
from job_scraper.scrapers.workday import (
    WorkdayLimiter,
    WorkdayScraper,
    parse_workday_url,
)

logger = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).parent / "companies.yaml"


def get_scrapers(settings: Settings | None = None) -> list[Scraper]:
    settings = settings or get_settings()
    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))

    scrapers: list[Scraper] = [
        *[AshbyScraper(c) for c in config.get("ashby", [])],
        *[GreenhouseScraper(c) for c in config.get("greenhouse", [])],
        *[LeverScraper(c) for c in config.get("lever", [])],
        HackernewsScraper(),
        RemoteOkScraper(),
    ]

    if peraton := config.get("peraton"):
        if settings.peraton_api_key:
            scrapers.append(PeratonScraper(peraton["host"], settings.peraton_api_key))
        else:
            logger.warning("PERATON_API_KEY is not set, skipping the Peraton scraper")

    if dice_urls := config.get("dice"):
        scrapers.append(DiceScraper(dice_urls))

    for entry in config.get("workable") or []:
        scrapers.append(
            WorkableScraper(entry["id"], entry["company"], entry.get("filters"))
        )

    # One limiter for every Workday scraper (Workday's limit is per IP), new on
    # each call: run_scrape calls this once per run, so a 429 lasts one run.
    workday_limiter = WorkdayLimiter()

    for url in config.get("workday", []):
        workday_url = parse_workday_url(url)

        if workday_url:
            scrapers.append(WorkdayScraper(workday_url, workday_limiter))
        else:
            logger.warning("Not a Workday Careers URL: %s", url)

    _check_duplicates(scrapers)
    return scrapers


def _check_duplicates(scrapers: list[Scraper]) -> None:
    # Postings are saved and closed per (source, company), so two scrapers for
    # the same board would close each other's postings on every run.
    seen: set[tuple[str, str | None]] = set()
    duplicates: list[str] = []

    for s in scrapers:
        key = (s.source, s.company)
        if key in seen:
            duplicates.append(s.label)
        seen.add(key)

    if duplicates:
        raise ValueError(
            f"{CONFIG_PATH.name} has more than one entry for: {', '.join(duplicates)}"
        )
