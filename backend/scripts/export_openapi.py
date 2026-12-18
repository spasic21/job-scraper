"""Write the API's OpenAPI schema to a file without starting the server.

Used by the frontend's `npm run gen:api`. create_app() doesn't touch the
database or Ollama (the lifespan does, at server start), and every setting
has a default, so this runs without a .env.
"""

import json
import sys
from pathlib import Path

from job_scraper.web.main import create_app

out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(create_app().openapi(), indent=2), encoding="utf-8")
