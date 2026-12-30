"""JSON answers: described in the prompt, always validated here, retried a few times.

The schema is only enforced by the server of the model on the last attempt: with gemma4 on
Ollama, constrained decoding misspelled words and sometimes repeated items until the output
limit, while the same prompt without it returned clean JSON.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Annotated, Any, TypeVar

from pydantic import BaseModel, BeforeValidator, ValidationError

from .client import Message, ModelClient
from .errors import AiError, InvalidOutput

logger = logging.getLogger(__name__)

def _first_number(value: Any) -> Any:
    """Small models write 12 as [12, 13], "12" or "[12]": keep the first line they cite."""
    if isinstance(value, list) and value:
        value = value[0]
    if isinstance(value, str) and (found := re.search(r"\d+", value)):
        return int(found[0])
    return value


LineNumber = Annotated[int, BeforeValidator(_first_number)]
T = TypeVar("T", bound=BaseModel)
MAX_ATTEMPTS = 3
_THINKING_RE = re.compile(r"^\s*<think>.*?</think>", re.DOTALL)


class OutputTooLong(InvalidOutput):
    """The model ran out of output tokens: a shorter input is the only remedy."""


def output_tokens(context: int) -> int:
    return min(4_096, context // 4)


def obj(**properties: Any) -> dict[str, Any]:
    """Object schema in the strict subset shared by Ollama and OpenAI."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def arr(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


STRING = {"type": "string"}
NUMBER = {"type": "integer"}
OPTIONAL_STRING = {"type": ["string", "null"]}


def skeleton(schema: dict[str, Any]) -> str:
    """Example of the expected object, readable by a small model."""

    def example(node: dict[str, Any]) -> Any:
        if node["type"] == "object":
            return {name: example(child) for name, child in node["properties"].items()}
        if node["type"] == "array":
            return [example(node["items"])]
        if node["type"] == "integer":
            return 12
        return "…" if node["type"] == "string" else "… ou null"

    return json.dumps(example(schema), ensure_ascii=False)


def parse_json(text: str, model: type[T]) -> T | None:
    text = _THINKING_RE.sub("", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        return model.model_validate_json(text[start : end + 1])
    except ValidationError:
        # Not logged: the message of the exception quotes the generated text.
        return None


async def generate(
    client: ModelClient, messages: list[Message], schema: dict[str, Any], model: type[T]
) -> T:
    messages = [
        {
            "role": "system",
            "content": f"{messages[0]['content']}\n\nRéponds uniquement avec cet objet JSON, "
            f"sans texte autour :\n{skeleton(schema)}",
        },
        *messages[1:],
    ]
    limit = output_tokens(await client.context_tokens())
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            result = await client.complete(
                messages,
                max_tokens=limit,
                schema=schema if attempt == MAX_ATTEMPTS else None,
                temperature=0.2 * attempt,
            )
        except AiError as exc:
            if exc.code != "ai_interrupted" or attempt == MAX_ATTEMPTS:
                raise
            logger.warning("Réponse IA coupée, nouvel essai", extra={"attempt": attempt})
            continue
        if result.truncated:
            raise OutputTooLong()
        parsed = parse_json(result.text, model)
        if parsed is not None:
            return parsed
        logger.warning(
            "Réponse IA invalide",
            extra={
                "model": client.connection.model,
                "attempt": attempt,
                "output_chars": len(result.text),
            },
        )
    raise InvalidOutput()
