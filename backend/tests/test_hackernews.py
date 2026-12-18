import asyncio

import httpx

from job_scraper.scrapers.hackernews import HackernewsScraper

STORY_ID = 100


def _comment(id_: int, text: str | None, parent_id: int = STORY_ID, children=()):
    return {
        "id": id_,
        "author": f"user{id_}",
        "text": text,
        "parent_id": parent_id,
        "story_id": STORY_ID,
        "type": "comment",
        "children": list(children),
    }


def _handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/search_by_date":
        return httpx.Response(
            200,
            json={
                "hits": [
                    {"objectID": "99", "title": "Ask HN: Who wants to be hired?"},
                    {
                        "objectID": str(STORY_ID),
                        "title": "Ask HN: Who is hiring? (December 2026)",
                    },
                ]
            },
        )

    assert request.url.path == f"/api/v1/items/{STORY_ID}"
    reply = _comment(3, "Is this remote?", parent_id=1)
    return httpx.Response(
        200,
        json={
            "id": STORY_ID,
            "type": "story",
            "children": [
                _comment(
                    1,
                    "Acme | Senior Engineer | Berlin | REMOTE | $150k<p>We build things.",
                    children=[reply],
                ),
                _comment(2, None),  # deleted
                _comment(
                    4,
                    "Location: Lagos Remote: yes Willing to relocate: yes "
                    "Role: Junior Product Manager Email: me@x.io",
                ),  # job seeker
                _comment(5, "We're hiring engineers, " + "email us. " * 10),
                # Well past the 1000 hits the search endpoint used to stop at.
                *(
                    _comment(i, f"Co{i} | Developer<p>Join us.")
                    for i in range(10, 1210)
                ),
            ],
        },
    )


def _fetch():
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            return await HackernewsScraper().fetch(client)

    return asyncio.run(run())


def test_fetch_returns_every_top_level_post():
    postings = _fetch()

    # 1 + 1 + 1200 posts; the deleted comment, the nested reply and the job
    # seeker are skipped.
    assert len(postings) == 1202
    assert {"3", "4"}.isdisjoint(p.posting_id for p in postings)


def test_fetch_parses_header_and_keeps_string_ids():
    acme = next(p for p in _fetch() if p.posting_id == "1")

    assert acme.company == "Acme"
    assert acme.title == "Senior Engineer"
    assert acme.compensation == "$150k"
    assert acme.remote is True
    assert acme.job_url == "https://news.ycombinator.com/item?id=1"


def test_fetch_falls_back_to_author_when_header_is_body_text():
    post = next(p for p in _fetch() if p.posting_id == "5")

    assert post.company == "user5"
