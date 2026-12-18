"""The server's entry point: `fastapi dev` and uvicorn load `app` from here.

Building the app reads settings (backend/.env), so it lives in its own module;
importing job_scraper.web.main reads nothing. Tests call create_app() instead.
"""

from job_scraper.web.main import create_app

app = create_app()
