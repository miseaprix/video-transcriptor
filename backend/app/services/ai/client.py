"""HTTP client for Ollama (native API) and OpenAI-compatible services.

Ollama is called through /api/chat and not /v1: only the native API accepts num_ctx,
and `truncate: false` makes a too long prompt fail instead of being cut silently.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from .errors import AiError, ContextExceeded
from .network import Locality, Provider, host_of, origin_of, resolve

CONNECT_TIMEOUT_SECONDS = 5.0
QUICK_TIMEOUT_SECONDS = 20.0
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_STREAM_BYTES = 32 * 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024
MAX_OUTPUT_CHARS = 200_000
MAX_MODELS = 500
MAX_PARALLEL_DETAILS = 6
CATALOGUE_TIMEOUT_SECONDS = 45.0
# Names under which compatible services announce the limit of a model, when they do.
_CONTEXT_FIELDS = ("context_length", "max_model_len", "context_window", "max_context_length")
# No tokenizer packs ordinary text this tightly: fewer tokens mean a cut prompt.
MAX_CHARS_PER_TOKEN = 9

Message = dict[str, str]
OnText = Callable[[str], Awaitable[None]]

_CONTEXT_RE = re.compile(
    r"context (size|length|window)|maximum context|context_length|prompt is too long|too many tokens",
    re.IGNORECASE,
)

_FORMAT_RE = re.compile(r"\bformat\b|schema|grammar|structured output", re.IGNORECASE)


@dataclass(frozen=True)
class Connection:
    provider: Provider
    base_url: str
    model: str
    context_tokens: int
    api_key: str | None = field(default=None, repr=False)
    allow_external: bool = False
    keep_alive_seconds: int = 60
    # Chat only: the model looks for context elsewhere, and may add it to its answers.
    own_sources: bool = False
    # Chat only: Open WebUI knowledge base searched for each question.
    knowledge_id: str | None = None


@dataclass(frozen=True)
class Completion:
    text: str
    truncated: bool
    prompt_tokens: int | None
    output_tokens: int | None


@dataclass(frozen=True)
class ModelInfo:
    max_context: int | None = None
    default_context: int | None = None
    capabilities: tuple[str, ...] = ()
    family: str = ""

    @property
    def writes(self) -> bool:
        """False for an embedding model. Old servers announce nothing: assumed true."""
        return not self.capabilities or "completion" in self.capabilities


def _http_error(status: int, model: str) -> AiError:
    if status in {401, 403}:
        return AiError(
            "Le serveur refuse l'accès. Vérifiez la clé API.", code="ai_unauthorized"
        )
    if 300 <= status < 400:
        return AiError(
            "Le serveur redirige vers une autre adresse, ce que l'application ne suit pas "
            "pour protéger la clé. Indiquez directement l'adresse finale.",
            code="ai_redirect",
        )
    if status == 404:
        return AiError(
            f"Introuvable sur ce serveur : vérifiez l'adresse, le type de service et le "
            f"modèle{f' « {model} »' if model else ''}.",
            code="ai_not_found",
        )
    if status == 429:
        return AiError(
            "Le service limite le nombre de demandes. Réessayez dans un moment.",
            code="ai_rate_limited",
            retryable=True,
        )
    if status >= 500:
        return AiError(
            f"Le serveur du modèle a échoué (code {status}). Il manque peut-être de mémoire "
            "graphique, ou il est occupé.",
            code="ai_server_error",
            retryable=True,
        )
    return AiError(f"Le serveur du modèle a refusé la demande (code {status}).", code="ai_refused")


def _refuses_format(status: int, detail: str) -> bool:
    return status in {400, 422, 500, 501} and _FORMAT_RE.search(detail) is not None


def _announced(entry: dict[str, Any]) -> ModelInfo:
    limits = [entry.get(field) for field in _CONTEXT_FIELDS]
    limit = next((value for value in limits if type(value) is int and value > 0), None)
    return ModelInfo(max_context=limit, default_context=limit)


def _unexpected() -> AiError:
    return AiError(
        "La réponse du serveur n'est pas celle attendue. Vérifiez l'adresse et le type de service.",
        code="ai_unexpected_response",
    )


class ModelClient:
    def __init__(
        self,
        connection: Connection,
        *,
        silence_timeout: float = 300.0,
        total_timeout: float = 900.0,
    ) -> None:
        self.connection = connection
        self.silence_timeout = silence_timeout
        self.total_timeout = total_timeout
        self._info: ModelInfo | None = None
        # Options refused by the server, not sent again.
        self._refused: set[str] = set()
        self.calls = 0
        self.prompt_chars = 0
        self.output_chars = 0
        # Documents announced by Open WebUI before its last answer.
        self.sources: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------
    async def locality(self) -> Locality:
        return (await resolve(self.connection.base_url)).locality

    @contextlib.asynccontextmanager
    async def _open(
        self,
        method: str,
        url: str,
        *,
        body: dict[str, Any] | None = None,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        read_timeout: float = QUICK_TIMEOUT_SECONDS,
        with_key: bool = True,
        check_external: bool = True,
        headers: dict[str, str] | None = None,
    ) -> AsyncIterator[httpx.Response]:
        parsed = httpx.URL(url)
        host = parsed.host
        target = await resolve(url)
        if check_external and target.locality == "external" and not self.connection.allow_external:
            raise AiError(
                f"« {host} » mène maintenant à un service hors de votre réseau. Rien n'a été "
                "envoyé : confirmez ce choix dans les réglages IA.",
                code="ai_external_unconfirmed",
            )
        headers = {
            **(headers or {}),
            "Host": parsed.netloc.decode("ascii"),
            "Accept-Encoding": "identity",
            "User-Agent": "transcribe",
        }
        if with_key and self.connection.api_key and origin_of(url) == origin_of(
            self.connection.base_url
        ):
            headers["Authorization"] = f"Bearer {self.connection.api_key}"
        timeout = httpx.Timeout(read_timeout, connect=CONNECT_TIMEOUT_SECONDS)
        # trust_env=False: neither a proxy nor .netrc may receive or add credentials.
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, trust_env=False
        ) as client:
            response: httpx.Response | None = None
            try:
                for address in target.addresses:
                    # Connect to the checked address: the name could change in between.
                    request = client.build_request(
                        method,
                        parsed.copy_with(host=address),
                        headers=headers,
                        json=body,
                        files=files,
                        extensions={"sni_hostname": host},
                    )
                    try:
                        response = await client.send(request, stream=True)
                        break
                    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                        failure = exc
                if response is None:
                    raise self._connect_error(host, failure)
                yield response
            except httpx.TimeoutException:
                raise AiError(
                    "Le serveur du modèle ne répond plus. Le modèle est peut-être en cours de "
                    "chargement ou la machine occupée. Réessayez.",
                    code="ai_timeout",
                    retryable=True,
                ) from None
            except (httpx.HTTPError, httpx.StreamError):
                raise AiError(
                    "La connexion au serveur du modèle a été coupée.",
                    code="ai_interrupted",
                    retryable=True,
                ) from None
            finally:
                if response is not None:
                    with contextlib.suppress(Exception):
                        await response.aclose()

    @staticmethod
    def _connect_error(host: str, failure: Exception) -> AiError:
        if "CERTIFICATE" in str(failure).upper():
            return AiError(
                f"Le certificat HTTPS de « {host} » n'est pas valide.", code="ai_bad_certificate"
            )
        hint = (
            " Dans Docker, cette adresse désigne le conteneur : utilisez l'adresse IP du serveur."
            if host in {"localhost", "127.0.0.1", "::1"}
            else ""
        )
        return AiError(
            f"Impossible de joindre « {host} ». Vérifiez l'adresse, le port et que le service "
            f"est démarré.{hint}",
            code="ai_unreachable",
            retryable=True,
        )

    @staticmethod
    async def _read(response: httpx.Response, limit: int, *, cut: bool = False) -> bytes:
        data = bytearray()
        async for chunk in response.aiter_raw():
            data += chunk
            if len(data) > limit:
                if cut:
                    return bytes(data[:limit])
                raise AiError("La réponse du serveur est trop volumineuse.", code="ai_too_large")
        return bytes(data)

    async def _json(
        self, method: str, url: str, body: dict[str, Any] | None = None, **options: Any
    ) -> dict[str, Any]:
        async with self._bounded(QUICK_TIMEOUT_SECONDS):
            async with self._open(method, url, body=body, **options) as response:
                if response.status_code != 200:
                    raise _http_error(response.status_code, self.connection.model)
                raw = await self._read(response, MAX_JSON_BYTES)
        try:
            data = json.loads(raw)
        except ValueError:
            raise _unexpected() from None
        if not isinstance(data, dict):
            raise _unexpected()
        return data

    @contextlib.asynccontextmanager
    async def _bounded(self, seconds: float) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(seconds):
                yield
        except TimeoutError:
            raise AiError(
                f"Le serveur du modèle n'a pas terminé en {round(seconds)} secondes.",
                code="ai_timeout",
                retryable=True,
            ) from None

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------
    async def _entries(self) -> dict[str, dict[str, Any]]:
        base = self.connection.base_url
        if self.connection.provider == "ollama":
            data = await self._json("GET", f"{base}/api/tags", check_external=False)
            entries, key = data.get("models"), "name"
        else:
            data = await self._json("GET", f"{base}/models", check_external=False)
            entries, key = data.get("data"), "id"
        if not isinstance(entries, list):
            raise _unexpected()
        named = {
            entry[key][:255]: entry
            for entry in entries[:MAX_MODELS]
            if isinstance(entry, dict) and isinstance(entry.get(key), str)
        }
        return dict(sorted(named.items(), key=lambda item: item[0].casefold()))

    async def list_models(self) -> list[str]:
        return list(await self._entries())

    async def catalogue(self) -> dict[str, ModelInfo]:
        """Every model with what the server says about it."""
        entries = await self._entries()
        if self.connection.provider != "ollama":
            return {name: _announced(entry) for name, entry in entries.items()}
        slots = asyncio.Semaphore(MAX_PARALLEL_DETAILS)

        async def details(name: str) -> ModelInfo:
            async with slots:
                try:
                    return await self._load_info(name)
                except AiError:  # one unreadable model must not hide the others
                    return ModelInfo()

        async with self._bounded(CATALOGUE_TIMEOUT_SECONDS):
            found = await asyncio.gather(*map(details, entries))
        return dict(zip(entries, found, strict=True))

    async def info(self) -> ModelInfo:
        if self._info is None:
            self._info = (
                await self._load_info(self.connection.model)
                if self.connection.provider == "ollama"
                else ModelInfo()
            )
        return self._info

    async def _load_info(self, model: str) -> ModelInfo:
        data = await self._json(
            "POST",
            f"{self.connection.base_url}/api/show",
            {"model": model},
            check_external=False,
        )
        model_info = data.get("model_info")
        details = data.get("details")
        family = str(details.get("family", "")) if isinstance(details, dict) else ""
        maximum = None
        if isinstance(model_info, dict):
            for key, value in model_info.items():
                if key.endswith(".context_length") and isinstance(value, int):
                    maximum = value
        declared = re.search(r"^num_ctx\s+(\d+)", str(data.get("parameters") or ""), re.MULTILINE)
        capabilities = data.get("capabilities")
        return ModelInfo(
            max_context=maximum,
            default_context=int(declared[1]) if declared else None,
            capabilities=tuple(map(str, capabilities)) if isinstance(capabilities, list) else (),
            family=family,
        )

    async def looks_like_ollama(self) -> bool:
        """Whether an "OpenAI-compatible" address is in fact an Ollama server."""
        try:
            data = await self._json(
                "GET",
                f"{origin_of(self.connection.base_url)}/api/version",
                with_key=False,
                check_external=False,
            )
        except AiError:
            return False
        return isinstance(data.get("version"), str)

    async def context_tokens(self) -> int:
        maximum = (await self.info()).max_context
        wanted = self.connection.context_tokens
        return min(wanted, maximum) if maximum else wanted

    # ------------------------------------------------------------------
    # Generation
    # ------------------------------------------------------------------
    async def complete(
        self,
        messages: list[Message],
        *,
        max_tokens: int,
        schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        on_text: OnText | None = None,
    ) -> Completion:
        self.calls += 1
        prompt_chars = sum(len(message["content"]) for message in messages)
        self.prompt_chars += prompt_chars
        async with self._bounded(self.total_timeout):
            if self.connection.provider == "ollama":
                result = await self._complete_ollama(
                    messages, max_tokens, schema, temperature, on_text
                )
            else:
                result = await self._complete_openai(
                    messages, max_tokens, schema, temperature, on_text
                )
                if (
                    result.prompt_tokens
                    and prompt_chars > 4_000
                    and result.prompt_tokens * MAX_CHARS_PER_TOKEN < prompt_chars
                ):
                    raise AiError(
                        "Le service n'a lu qu'une partie du texte : sa taille de contexte est "
                        "plus petite que celle indiquée dans les réglages IA. Si c'est un "
                        "serveur Ollama, choisissez le type « Ollama ».",
                        code="ai_prompt_truncated",
                    )
        self.output_chars += len(result.text)
        return result

    async def _detail(self, response: httpx.Response) -> str:
        return (await self._read(response, MAX_ERROR_BYTES, cut=True)).decode("utf-8", "replace")

    def _raise_refusal(self, response: httpx.Response, detail: str) -> None:
        if response.status_code in {400, 413, 422, 500} and _CONTEXT_RE.search(detail):
            raise ContextExceeded()
        raise _http_error(response.status_code, self.connection.model)

    async def _lines(self, response: httpx.Response) -> AsyncIterator[bytes]:
        pending = bytearray()
        received = 0
        async for chunk in response.aiter_raw():
            received += len(chunk)
            if received > MAX_STREAM_BYTES:
                raise AiError("La réponse du modèle est trop volumineuse.", code="ai_too_large")
            pending += chunk
            while (position := pending.find(b"\n")) >= 0:
                line = bytes(pending[:position]).strip()
                del pending[: position + 1]
                if line:
                    yield line
        if pending.strip():
            yield bytes(pending).strip()

    async def _think(self) -> bool | str | None:
        info = await self.info()
        if "thinking" not in info.capabilities:
            return None
        # gpt-oss always reasons; only the amount can be reduced.
        return "low" if info.family == "gptoss" else False

    async def _complete_ollama(
        self,
        messages: list[Message],
        max_tokens: int,
        schema: dict[str, Any] | None,
        temperature: float,
        on_text: OnText | None,
    ) -> Completion:
        body: dict[str, Any] = {
            "model": self.connection.model,
            "messages": messages,
            "stream": True,
            "truncate": False,
            "shift": False,
            "keep_alive": max(self.connection.keep_alive_seconds, 60),
            "options": {
                "num_ctx": await self.context_tokens(),
                "num_predict": max_tokens,
                "temperature": temperature,
            },
        }
        if schema is not None and "format" not in self._refused:
            body["format"] = schema
        think = await self._think()
        if think is not None:
            body["think"] = think

        # The server of some models cannot enforce a schema: ask again without it.
        while True:
            async with self._open(
                "POST",
                f"{self.connection.base_url}/api/chat",
                body=body,
                read_timeout=self.silence_timeout,
            ) as response:
                if response.status_code != 200:
                    detail = await self._detail(response)
                    if "format" in body and _refuses_format(response.status_code, detail):
                        self._refused.add("format")
                        del body["format"]
                        continue
                    self._raise_refusal(response, detail)
                return await self._read_ollama(response, on_text)

    async def _read_ollama(self, response: httpx.Response, on_text: OnText | None) -> Completion:
        parts = _TextCollector(on_text)
        async for line in self._lines(response):
            event = _parse_event(line)
            if event.get("error"):
                if _CONTEXT_RE.search(str(event["error"])):
                    raise ContextExceeded()
                raise _http_error(500, self.connection.model)
            message = event.get("message")
            if isinstance(message, dict):
                await parts.add(message.get("content"))
            if event.get("done"):
                return Completion(
                    text=parts.text,
                    truncated=event.get("done_reason") == "length",
                    prompt_tokens=_as_int(event.get("prompt_eval_count")),
                    output_tokens=_as_int(event.get("eval_count")),
                )
        raise _cut_short()

    def _openai_body(
        self,
        messages: list[Message],
        max_tokens: int,
        schema: dict[str, Any] | None,
        temperature: float,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.connection.model,
            "messages": messages,
            "stream": True,
        }
        limit = "max_completion_tokens" if "max_tokens" in self._refused else "max_tokens"
        body[limit] = max_tokens
        if "temperature" not in self._refused:
            body["temperature"] = temperature
        if "stream_options" not in self._refused:
            body["stream_options"] = {"include_usage": True}
        if self.connection.knowledge_id:
            body["files"] = [{"type": "collection", "id": self.connection.knowledge_id}]
        if schema is not None and "response_format" not in self._refused:
            body["response_format"] = (
                {"type": "json_object"}
                if "json_schema" in self._refused
                else {
                    "type": "json_schema",
                    "json_schema": {"name": "resultat", "strict": True, "schema": schema},
                }
            )
        return body

    async def _complete_openai(
        self,
        messages: list[Message],
        max_tokens: int,
        schema: dict[str, Any] | None,
        temperature: float,
        on_text: OnText | None,
    ) -> Completion:
        # Compatible services differ on optional parameters: each refusal removes one.
        while True:
            body = self._openai_body(messages, max_tokens, schema, temperature)
            async with self._open(
                "POST",
                f"{self.connection.base_url}/chat/completions",
                body=body,
                read_timeout=self.silence_timeout,
            ) as response:
                if response.status_code in {400, 422, 501}:
                    detail = await self._detail(response)
                    if _CONTEXT_RE.search(detail):
                        raise ContextExceeded()
                    refused = self._refused_option(detail, body)
                    if refused is None:
                        raise _http_error(response.status_code, self.connection.model)
                    self._refused.add(refused)
                    continue
                if response.status_code != 200:
                    self._raise_refusal(response, await self._detail(response))
                return await self._read_openai(response, on_text)

    @staticmethod
    def _refused_option(detail: str, body: dict[str, Any]) -> str | None:
        for option in ("stream_options", "max_tokens", "temperature"):
            if option in body and option in detail:
                return option
        wanted = body.get("response_format")
        if wanted is None:
            return None
        return "json_schema" if wanted["type"] == "json_schema" else "response_format"

    async def _read_openai(self, response: httpx.Response, on_text: OnText | None) -> Completion:
        self.sources = []
        parts = _TextCollector(on_text)
        reason: str | None = None
        usage: dict[str, Any] = {}
        async for line in self._lines(response):
            if not line.startswith(b"data:"):
                if line.startswith(b"{"):  # error sent instead of a stream
                    raise _unexpected()
                continue
            payload = line[5:].strip()
            if payload == b"[DONE]":
                break
            event = _parse_event(payload)
            if event.get("error"):
                raise _http_error(500, self.connection.model)
            if isinstance(event.get("sources"), list):  # Open WebUI, before the answer
                self.sources = event["sources"]
            if isinstance(event.get("usage"), dict):
                usage = event["usage"]
            choices = event.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                delta = choices[0].get("delta")
                if isinstance(delta, dict):
                    await parts.add(delta.get("content"))
                reason = choices[0].get("finish_reason") or reason
        if reason is None:
            raise _cut_short()
        return Completion(
            text=parts.text,
            truncated=reason == "length",
            prompt_tokens=_as_int(usage.get("prompt_tokens")),
            output_tokens=_as_int(usage.get("completion_tokens")),
        )

    async def release(self) -> None:
        """Free the GPU right away when asked to; otherwise keep_alive does it."""
        if (
            self.connection.provider != "ollama"
            or self.connection.keep_alive_seconds > 0
            or not self.calls
        ):
            return
        with contextlib.suppress(AiError):
            await self._json(
                "POST",
                f"{self.connection.base_url}/api/generate",
                {"model": self.connection.model, "keep_alive": 0},
            )


class _TextCollector:
    def __init__(self, on_text: OnText | None) -> None:
        self.text = ""
        self._on_text = on_text

    async def add(self, piece: Any) -> None:
        if not isinstance(piece, str) or not piece:
            return
        self.text += piece
        if len(self.text) > MAX_OUTPUT_CHARS:
            raise AiError("La réponse du modèle est trop volumineuse.", code="ai_too_large")
        if self._on_text is not None:
            await self._on_text(self.text)


def _cut_short() -> AiError:
    return AiError(
        "La réponse du modèle a été coupée avant la fin.", code="ai_interrupted", retryable=True
    )


def _parse_event(line: bytes) -> dict[str, Any]:
    try:
        event = json.loads(line)
    except ValueError:
        raise _unexpected() from None
    if not isinstance(event, dict):
        raise _unexpected()
    return event


def _as_int(value: Any) -> int | None:
    return value if isinstance(value, int) else None


def connection_label(connection: Connection) -> str:
    return host_of(connection.base_url)
