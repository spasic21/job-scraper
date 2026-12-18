// These mirror the backend: sources are the scrapers in
// backend/src/job_scraper/scrapers/registry.py, and TECH matches TECHNOLOGIES
// in scrapers/utility.py (the keyword match that fills each posting's stack).
// Adding a source or technology means updating both sides.

export const SOURCE_LABELS: Record<string, string> = {
    ashby: "Ashby",
    dice: "Dice",
    greenhouse: "Greenhouse",
    hackernews: "Hacker News",
    lever: "Lever",
    peraton: "Peraton",
    remoteok: "RemoteOK",
    workable: "Workable",
    workday: "Workday",
};

export const TECH = ["Java", "Spring Boot", "Python", "FastAPI", "JavaScript", "React"];
