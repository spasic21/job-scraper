import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx
from ollama import AsyncClient, ResponseError
from pydantic import BaseModel, ValidationError

from job_scraper.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLM:
    """The Ollama client plus the settings it runs with. Created once at
    startup (see web/main.py lifespan) and passed to everything that calls the
    model."""

    client: Any  # ollama.AsyncClient, or a test double with the same chat()
    settings: Settings

    @classmethod
    def from_settings(cls, settings: Settings) -> LLM:
        return cls(AsyncClient(host=settings.ollama_host, timeout=120), settings)

    async def aclose(self) -> None:
        await self.client.close()


class LLMError(Exception):
    """Base class for failures talking to the LLM."""


class LLMUnavailableError(LLMError):
    """Ollama can't be reached: not running, wrong host, or the connection dropped."""


class LLMTimeoutError(LLMError):
    """Ollama accepted the request but didn't answer in time."""


class LLMResponseError(LLMError):
    """Ollama answered, but with an error or output that doesn't fit the schema."""


class LLMPromptTooLongError(LLMError):
    """The prompt can't fit in the context window, even with untrusted text
    trimmed. A configuration problem: num_ctx is too small."""


# Token budgeting. When a prompt doesn't fit in num_ctx, Ollama drops tokens from
# the *start* of the prompt without raising, so the system prompt and its
# prompt-injection rules are lost first (verified on Ollama 0.40.22). Callers trim untrusted text to fit with
# prompt_char_budget() so that never happens.
#
# There's no tokenizer here, so sizes are estimated from character counts.
# Measured with qwen3:14b on stored job descriptions: median ~5 chars per token,
# densest ~3.5. 3 stays safe for the densest text.
CHARS_PER_TOKEN = 3
# Chat template tokens around the two messages.
TEMPLATE_TOKENS = 64
# Warn when a response used this much of the context window.
CONTEXT_WARN_RATIO = 0.95
# How much of invalid model output to log. The output can contain resume-derived
# text (cover letters, outreach emails), so never log all of it.
LOG_PREFIX_CHARS = 80


def _strip_titles(node: Any) -> Any:
    # Pydantic adds a "title" to every field. It costs tokens and tells the model
    # nothing. Only drop string values, so a field *named* "title" stays.
    if isinstance(node, dict):
        return {
            k: _strip_titles(v)
            for k, v in node.items()
            if not (k == "title" and isinstance(v, str))
        }

    if isinstance(node, list):
        return [_strip_titles(v) for v in node]

    return node


def _system_prompt(system: str, schema: type[BaseModel]) -> str:
    # format= only constrains the JSON *structure*; the model never sees the field
    # descriptions unless they're in the prompt, and several carry instructions
    # (JobDigest, CoverLetter). Keep them, compactly.
    schema_text = json.dumps(
        _strip_titles(schema.model_json_schema()), separators=(",", ":")
    )

    return (
        f"{system}\n\n"
        "Respond with a JSON object matching this schema. "
        f"Follow each field's description:\n{schema_text}"
    )


def _estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


def prompt_char_budget(
    system: str, schema: type[BaseModel], max_output_tokens: int, num_ctx: int
) -> int:
    """Characters the user message may use so that the system prompt, the user
    message and the reply all fit in a num_ctx-token context window."""

    tokens_left = (
        num_ctx
        - max_output_tokens
        - TEMPLATE_TOKENS
        - _estimate_tokens(_system_prompt(system, schema))
    )

    return max(0, tokens_left * CHARS_PER_TOKEN)


def truncate(text: str, max_chars: int, what: str) -> str:
    """Cut `text` to `max_chars`, logging when that drops anything."""

    max_chars = max(0, max_chars)

    if len(text) > max_chars:
        logger.info(
            "Truncated %s from %d to %d chars to fit the context window",
            what,
            len(text),
            max_chars,
        )

        return text[:max_chars]

    return text


# Untrusted text (scraped postings, model output derived from them) goes inside
# a tag. Angle brackets in it become same-length look-alikes so it can't open
# or close a prompt tag. Lengths don't change, so budget math stays correct.
_NEUTRALIZE = str.maketrans({"<": "‹", ">": "›", "＜": "‹", "＞": "›"})


def wrap_untrusted(tag: str, text: str) -> str:
    """`<tag>\\n{text}\\n</tag>` with angle brackets in `text` neutralized."""

    return f"<{tag}>\n{text.translate(_NEUTRALIZE)}\n</{tag}>"


def wrap_overhead(tag: str) -> int:
    """Characters wrap_untrusted adds around the text, for budget math."""

    return len(wrap_untrusted(tag, ""))


def _warn_if_context_full(response: Any, what: str, num_ctx: int) -> None:
    # A safety net for the character estimate, using Ollama's real token counts.
    # prompt_eval_count is the full prompt length even when a cached prefix is
    # reused, and it stops at num_ctx when the prompt was truncated.
    prompt_tokens = getattr(response, "prompt_eval_count", None) or 0
    output_tokens = getattr(response, "eval_count", None) or 0

    if prompt_tokens + output_tokens >= num_ctx * CONTEXT_WARN_RATIO:
        logger.warning(
            "%s used %d prompt + %d output tokens of num_ctx=%d; the start of the "
            "prompt may have been dropped. Raise OLLAMA_NUM_CTX or trim the input.",
            what,
            prompt_tokens,
            output_tokens,
            num_ctx,
        )


async def complete[T: BaseModel](
    llm: LLM,
    system: str,
    user: str,
    schema: type[T],
    temperature: float = 0.0,
    max_output_tokens: int = 1024,
) -> T:
    """Ask the model for a JSON object matching `schema`.

    `user` must fit prompt_char_budget(system, schema, max_output_tokens, num_ctx);
    trim untrusted text with truncate() before building it.

    Raises an `LLMError` subclass on failure instead of returning None, so
    callers can tell "Ollama is down" apart from "the model gave bad output".
    """
    num_ctx = llm.settings.ollama_num_ctx
    budget = prompt_char_budget(system, schema, max_output_tokens, num_ctx)

    # Sending it anyway would silently drop the system prompt, so refuse. Callers
    # trim untrusted text to the budget, so this only happens when the fixed parts
    # (system prompt, resume, digest) don't fit on their own.
    if len(user) > budget:
        raise LLMPromptTooLongError(
            f"The {schema.__name__} prompt doesn't fit in num_ctx={num_ctx} "
            f"({len(user)} chars, budget {budget}). Raise OLLAMA_NUM_CTX in .env."
        )

    try:
        response = await llm.client.chat(
            model=llm.settings.ollama_model,
            messages=[
                {"role": "system", "content": _system_prompt(system, schema)},
                {"role": "user", "content": user},
            ],
            format=schema.model_json_schema(),
            # num_predict caps the reply so prompt + reply can't outgrow num_ctx.
            options={
                "temperature": temperature,
                "num_ctx": num_ctx,
                "num_predict": max_output_tokens,
            },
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
            f"Can't reach Ollama at {llm.settings.ollama_host}. Is it running?"
        ) from e
    except ResponseError as e:
        # e.g. "model 'x' not found (status code: 404)"
        raise LLMResponseError(f"Ollama returned an error: {e}") from e

    _warn_if_context_full(response, schema.__name__, num_ctx)

    content = response.message.content

    if not content:
        raise LLMResponseError("Ollama returned an empty response")

    try:
        return schema.model_validate_json(content)
    except ValidationError as e:
        logger.warning(
            "LLM output failed %s validation (%d chars, starts %r): %s",
            schema.__name__,
            len(content),
            content[:LOG_PREFIX_CHARS],
            # Field locations and error types only, not the offending values.
            [
                (".".join(map(str, err["loc"])), err["type"])
                for err in e.errors(include_input=False, include_url=False)
            ],
        )

        raise LLMResponseError(
            f"Model output didn't match the {schema.__name__} schema"
        ) from e
