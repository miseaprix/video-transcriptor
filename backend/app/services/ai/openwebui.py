"""Knowledge bases of Open WebUI 0.14: list, create, send a file into one, delete it.

Routes, from backend/open_webui/routers of the tag v0.14.3, mounted under /api/v1 (main.py):
- GET  /knowledge/?page=N          knowledge.py, 30 bases per page, {"items", "total"}
- POST /knowledge/create            knowledge.py, {"name", "description"}
- POST /files/                      files.py, multipart "file"; processed in the background
- GET  /files/{id}/process/status   files.py, {"status": pending|completed|failed, "error"}
- POST /knowledge/{id}/file/add     knowledge.py, {"file_id"}; indexes the file into the base
- DELETE /files/{id}                files.py, removes it from every base, then deletes it

The transport is the one of the model client: no redirect, the key only for its own origin,
and remote bodies never shown nor logged.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from urllib.parse import quote

import httpx

from .client import MAX_JSON_BYTES, QUICK_TIMEOUT_SECONDS, Connection, ModelClient
from .errors import AiError

MAX_PAGES = 20
INDEX_TIMEOUT_SECONDS = 300.0
POLL_SECONDS = 1.0


def api_root(base_url: str) -> str:
    """Address of Open WebUI itself, from the one of its OpenAI-compatible API."""
    url = httpx.URL(base_url)
    path = url.path.rstrip("/")
    for suffix in ("/api/v1", "/api", "/v1"):
        if path.endswith(suffix):
            path = path.removesuffix(suffix)
            break
    return str(url.copy_with(path=path or "/")).rstrip("/")


def _error(status: int, action: str) -> AiError:
    if status in {401, 403}:
        return AiError(
            "Open WebUI refuse la clé API de ce paramétrage. Vérifiez-la dans les réglages IA.",
            code="kb_unauthorized",
        )
    if 300 <= status < 400:
        return AiError(
            "Open WebUI redirige vers une autre adresse : indiquez l'adresse finale.",
            code="kb_redirect",
        )
    if status == 404:
        return AiError(
            "Introuvable dans Open WebUI : l'adresse du paramétrage doit finir par /api.",
            code="kb_not_found",
        )
    if status == 413:
        return AiError("Open WebUI refuse ce document : il est trop volumineux.", code="kb_too_large")
    if status == 429 or status >= 500:
        return AiError(
            f"Open WebUI n'a pas pu {action} (code {status}). Nouvel essai plus tard.",
            code="kb_server_error",
            retryable=True,
        )
    return AiError(
        f"Open WebUI a refusé : impossible de {action} (code {status}). La base existe-t-elle "
        "encore, et cette clé peut-elle y écrire ?",
        code="kb_refused",
    )


class OpenWebUI:
    def __init__(self, connection: Connection, *, index_timeout: float = INDEX_TIMEOUT_SECONDS):
        self.http = ModelClient(connection)
        self.root = api_root(connection.base_url)
        self.index_timeout = index_timeout

    async def _call(
        self,
        method: str,
        path: str,
        action: str,
        *,
        body: dict[str, Any] | None = None,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        accept: tuple[int, ...] = (200,),
        timeout: float = QUICK_TIMEOUT_SECONDS,
    ) -> Any:
        http = self.http
        async with http._bounded(timeout):
            async with http._open(
                method, f"{self.root}/api/v1{path}", body=body, files=files, read_timeout=timeout
            ) as response:
                status = response.status_code
                raw = await http._read(response, MAX_JSON_BYTES)
        if status not in accept:
            raise _error(status, action)
        if status != 200:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            raise AiError(
                "La réponse d'Open WebUI n'est pas celle attendue. Vérifiez l'adresse.",
                code="kb_unexpected_response",
            ) from None

    async def bases(self) -> list[dict[str, Any]]:
        """Bases this key may write into, by name."""
        found: dict[str, dict[str, Any]] = {}
        for page in range(1, MAX_PAGES + 1):
            data = await self._call("GET", f"/knowledge/?page={page}", "lister les bases")
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list) or not items:
                break
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    found[item["id"]] = {
                        "id": item["id"][:100],
                        "name": str(item.get("name") or item["id"])[:200],
                        "writable": item.get("write_access") is not False,
                    }
            if len(found) >= int(data.get("total") or 0):
                break
        return sorted(found.values(), key=lambda item: item["name"].casefold())

    async def create_base(self, name: str) -> dict[str, Any]:
        data = await self._call(
            "POST",
            "/knowledge/create",
            "créer la base",
            body={"name": name, "description": "Transcriptions envoyées par Transcribe."},
        )
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            raise AiError("Open WebUI n'a pas créé la base.", code="kb_unexpected_response")
        return {"id": data["id"][:100], "name": str(data.get("name") or name)[:200], "writable": True}

    async def send(self, knowledge_id: str, filename: str, text: str) -> str:
        """Put a Markdown document into a base; its file identifier."""
        data = await self._call(
            "POST",
            "/files/",
            "recevoir le document",
            files={"file": (filename, text.encode("utf-8"), "text/markdown")},
            timeout=60.0,
        )
        file_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(file_id, str) or not file_id:
            raise AiError("Open WebUI n'a pas enregistré le document.", code="kb_unexpected_response")
        try:
            await self._processed(file_id)
            await self._call(
                "POST",
                f"/knowledge/{quote(knowledge_id, safe='')}/file/add",
                "ajouter le document à la base",
                body={"file_id": file_id},
                timeout=self.index_timeout,
            )
        except BaseException:
            # Not left behind, outside any base.
            try:
                await asyncio.shield(self.delete(file_id))
            except (AiError, asyncio.CancelledError):
                pass
            raise
        return file_id[:100]

    async def _processed(self, file_id: str) -> None:
        deadline = time.monotonic() + self.index_timeout
        while True:
            data = await self._call(
                "GET", f"/files/{quote(file_id, safe='')}/process/status", "lire le document"
            )
            status = data.get("status") if isinstance(data, dict) else None
            if status == "completed":
                return
            if status == "failed":
                raise AiError(
                    "Open WebUI n'a pas pu lire le document (modèle d'embedding indisponible ?).",
                    code="kb_processing_failed",
                    retryable=True,
                )
            if time.monotonic() > deadline:
                raise AiError(
                    "Open WebUI n'a pas fini de lire le document à temps.",
                    code="kb_timeout",
                    retryable=True,
                )
            await asyncio.sleep(POLL_SECONDS)

    async def delete(self, file_id: str) -> None:
        """Remove a document from its base and from Open WebUI; already gone is fine."""
        await self._call(
            "DELETE",
            f"/files/{quote(file_id, safe='')}",
            "retirer le document",
            accept=(200, 404),
            timeout=60.0,
        )

    async def models(self) -> list[str]:
        return await self.http.list_models()
