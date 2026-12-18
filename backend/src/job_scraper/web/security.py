from collections.abc import Iterable

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# "same-origin": the app's own page (including through the Vite proxy).
# "none": typed into the address bar, a bookmark, or a non-fetch client.
ALLOWED_FETCH_SITES = {"same-origin", "none"}


class BlockCrossSiteWritesMiddleware:
    """Reject state-changing requests that a browser sends from another site.

    Without this, any page the user visits can fire "simple" cross-origin POSTs
    (no CORS preflight) at the local API: start scrapes or LLM jobs. Browsers
    always set Sec-Fetch-Site. Non-browser clients like curl don't, so a request
    without the header is allowed.

    A write from another site is let through only if its Origin header is one
    of `allowed_origins` (CORS_ORIGINS), matched exactly like CORSMiddleware
    does. "*" is not a wildcard here: it would let every site write again.
    """

    def __init__(self, app: ASGIApp, allowed_origins: Iterable[str] = ()) -> None:
        self.app = app
        self.allowed_origins = frozenset(allowed_origins) - {"*"}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS:
            headers = dict(scope["headers"])
            site = headers.get(b"sec-fetch-site", b"").decode("latin-1").lower()

            origin = headers.get(b"origin", b"").decode("latin-1")

            if (
                site
                and site not in ALLOWED_FETCH_SITES
                and origin not in self.allowed_origins
            ):
                response = PlainTextResponse("Cross-site request blocked", 403)
                await response(scope, receive, send)
                return

        await self.app(scope, receive, send)
