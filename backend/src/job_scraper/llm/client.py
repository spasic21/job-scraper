import json
import logging

from ollama import AsyncClient, ResponseError
from pydantic import BaseModel, ValidationError

from job_scraper.config import settings

logger = logging.getLogger(__name__)

_client = AsyncClient(host=settings.ollama_host, timeout=120)


async def complete[T: BaseModel](
    system: str, user: str, schema: type[T], temperature: float = 0.0
) -> T | None:
    json_schema = schema.model_json_schema()
    system_with_schema = (
        f"{system}\n\n"
        "Respond with a JSON object matching this schema. "
        "Follow each field's description: \n"
        f"{json.dumps(json_schema, indent=2)}"
    )

    try:
        response = await _client.chat(
            model=settings.ollama_model,
            messages=[
                {"role": "system", "content": system_with_schema},
                {"role": "user", "content": user},
            ],
            format=json_schema,
            options={"temperature": temperature, "num_ctx": 8192},
            think=False,
            keep_alive="1m",
        )
    except ResponseError:
        logger.exception("Ollama request failed")

        return None

    content = response.message.content

    if not content:
        logger.warning("Ollama response is empty")

        return None

    try:
        return schema.model_validate_json(content)
    except ValidationError:
        logger.exception("Failed to validate response: %s", content)

        return None
