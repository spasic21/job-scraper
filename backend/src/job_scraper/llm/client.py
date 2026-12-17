import json
import logging

import httpx
from ollama import AsyncClient, ResponseError
from pydantic import BaseModel, ValidationError

from job_scraper.config import settings

logger = logging.getLogger(__name__)

_client = AsyncClient(host=settings.ollama_host, timeout=120)


class LLMError(Exception):
    """Base class for failures talking to the LLM."""


class LLMUnavailableError(LLMError):
    """Ollama can't be reached: not running, wrong host, or the connection dropped."""


class LLMTimeoutError(LLMError):
    """Ollama accepted the request but didn't answer in time."""


class LLMResponseError(LLMError):
    """Ollama answered, but with an error or output that doesn't fit the schema."""


async def complete[T: BaseModel](
    system: str, user: str, schema: type[T], temperature: float = 0.0
) -> T:
    """Ask the model for a JSON object matching `schema`.

    Raises an `LLMError` subclass on failure instead of returning None, so
    callers can tell "Ollama is down" apart from "the model gave bad output".
    """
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
    # TimeoutException must come before TransportError, its parent class
    except httpx.TimeoutException as e:
        raise LLMTimeoutError(f"Ollama timed out ({type(e).__name__})") from e
    # The ollama client turns httpx.ConnectError into the builtin ConnectionError;
    # other transport failures (dropped connection, protocol errors) arrive raw.
    except (ConnectionError, httpx.TransportError) as e:
        raise LLMUnavailableError(
            f"Can't reach Ollama at {settings.ollama_host}. Is it running?"
        ) from e
    except ResponseError as e:
        # e.g. "model 'x' not found (status code: 404)"
        raise LLMResponseError(f"Ollama returned an error: {e}") from e

    content = response.message.content

    if not content:
        raise LLMResponseError("Ollama returned an empty response")

    try:
        return schema.model_validate_json(content)
    except ValidationError as e:
        logger.warning("LLM output failed %s validation: %s", schema.__name__, content)

        raise LLMResponseError(
            f"Model output didn't match the {schema.__name__} schema"
        ) from e
