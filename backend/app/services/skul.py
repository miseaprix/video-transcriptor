"""The report of each transcription of a folder, as a note of Skul.

Skul is an Obsidian vault served by obsidian-mcp, an MCP server (streamable HTTP, bearer
token) that writes only through verbs. Verbs used, from server/app.py of obsidian-mcp:
- vault_ingest(source_url, titre, auteur_source, domaine, contenu): verbs.py `ingest`. Creates
  wiki/sources/<domaine>/<titre>.md, deduplicated on the source URL (identity.py
  `source_existante`): for a URL already ingested it creates nothing and returns the note,
  its revision and its sections.
- vault_update(chemin, revision_lue, operations): updater.py `appliquer`. remplacer_section,
  ajouter_section, definir_frontmatter; refused when the note changed since it was read.
- vault_get(reference): the path and the revision of a note.
- vault_rules: read only, to test the connection.
There is no verb to delete: a note whose transcription is gone is marked `status: archived`.

The stable key is the address of the transcription in Transcribe. Only the report goes to
Skul, never what was said.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
from pydantic import BaseModel, Field

from ..config import Settings
from ..database import session_scope
from ..models import AppSetting, Folder, SkulNote, Transcription, TranscriptionFolder, utc_now
from .ai.client import MAX_JSON_BYTES, QUICK_TIMEOUT_SECONDS, Connection, ModelClient
from .ai.errors import AiError
from .ai.network import host_of, normalise_base_url, origin_of
from .ai.secrets import SecretStore
from .ai.settings import check_key
from .knowledge import SyncQueue, _duration, _one_line, meeting, meeting_date, report_sections

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

SETTINGS_KEY = "skul"
SECRET_SLOT = "skul"
DEFAULT_URL = "https://obsidian-mcp.example.org/mcp"
PROTOCOL_VERSION = "2025-06-18"
# rules.py of obsidian-mcp: the domains of the vault.
DOMAINS = ("ai-ml", "devops", "stem", "islam", "gaming", "personal")
TAG_RE = re.compile(r"^[\w][\w/-]{0,49}$")
MAX_TAGS = 10
# Sections written by Transcribe; anything else in the note is left alone.
SECTIONS = ("Réunion", "Compte-rendu", "Décisions", "Actions")


# ----------------------------------------------------------------------
# Settings: the address of the server, its token, and the address of Transcribe
# ----------------------------------------------------------------------
class SkulSettingsIn(BaseModel):
    url: str = Field(default="", max_length=500)
    public_url: str = Field(default="", max_length=500)
    # None keeps the saved token, as long as the origin has not changed.
    token: str | None = Field(default=None, max_length=4_096)
    clear_token: bool = False


def _url(raw: str, what: str) -> str:
    text = raw.strip()
    try:
        path = httpx.URL(text).path.strip("/")
    except (httpx.InvalidURL, ValueError, TypeError):
        path = ""
    if what == "skul" and not path:
        raise AiError(
            "L'adresse de Skul doit finir par /mcp.", code="skul_invalid_url", status_code=422
        )
    url = normalise_base_url(text, "openai")
    # normalise_base_url gives /v1 to an address without path: not wanted here.
    return url if path else origin_of(url).removesuffix(":443").removesuffix(":80")


class SkulSettings:
    def __init__(self, session_factory: sessionmaker[Session], secrets: SecretStore) -> None:
        self.session_factory = session_factory
        self.secrets = secrets

    def _stored(self) -> dict[str, Any]:
        with session_scope(self.session_factory) as db:
            setting = db.get(AppSetting, SETTINGS_KEY)
            return dict(setting.value) if setting else {}

    def public(self) -> dict[str, Any]:
        stored = self._stored()
        url = stored.get("url") or ""
        has_token = bool(url and self.secrets.get(SECRET_SLOT, origin_of(url)))
        return {
            "url": url or DEFAULT_URL,
            "public_url": stored.get("public_url") or "",
            "has_token": has_token,
            "configured": bool(url and has_token and stored.get("public_url")),
            "domains": list(DOMAINS),
        }

    def save(self, payload: SkulSettingsIn) -> dict[str, Any]:
        url = _url(payload.url or DEFAULT_URL, "skul")
        public_url = _url(payload.public_url, "transcribe") if payload.public_url.strip() else ""
        token = check_key(payload.token)
        previous = self._stored().get("url")
        if payload.clear_token:
            self.secrets.update({SECRET_SLOT: None})
        elif token:
            self.secrets.update({SECRET_SLOT: (token, origin_of(url))})
        elif previous and origin_of(previous) != origin_of(url):
            # The token belongs to the old server: it does not follow the address.
            self.secrets.update({SECRET_SLOT: None})
        with session_scope(self.session_factory) as db:
            db.merge(AppSetting(key=SETTINGS_KEY, value={"url": url, "public_url": public_url}))
        return self.public()

    def client(self) -> Mcp:
        stored = self._stored()
        url = stored.get("url") or ""
        token = self.secrets.get(SECRET_SLOT, origin_of(url)) if url else None
        if not url or not token:
            raise AiError(
                "Skul n'est pas configuré : indiquez son adresse et son jeton dans les réglages.",
                code="skul_not_configured",
            )
        return Mcp(url, token)

    def link_of(self, transcription_id: str) -> str:
        public_url = self._stored().get("public_url")
        if not public_url:
            raise AiError(
                "Indiquez l'adresse de Transcribe dans les réglages de Skul : chaque note y "
                "renvoie, et c'est elle qui l'identifie.",
                code="skul_not_configured",
            )
        return f"{public_url}/transcriptions/{transcription_id}"


# ----------------------------------------------------------------------
# MCP over streamable HTTP: initialize, notifications/initialized, then tools/call
# ----------------------------------------------------------------------
def _error(status: int) -> AiError:
    if status in {401, 403}:
        return AiError("Skul refuse le jeton. Vérifiez-le dans les réglages.", code="skul_unauthorized")
    if 300 <= status < 400:
        return AiError(
            "Skul redirige vers une autre adresse : indiquez l'adresse finale.",
            code="skul_redirect",
        )
    if status == 404:
        return AiError(
            "Introuvable : l'adresse de Skul doit finir par /mcp.", code="skul_not_found"
        )
    if status == 429 or status >= 500:
        return AiError(
            f"Skul n'a pas pu répondre (code {status}). Nouvel essai plus tard.",
            code="skul_server_error",
            retryable=True,
        )
    return AiError(f"Skul a refusé la demande (code {status}).", code="skul_refused")


TRANSPORT = {
    "ai_unreachable": "Impossible de joindre Skul (« {host} »). Nouvel essai plus tard.",
    "ai_timeout": "Skul ne répond pas (« {host} »). Nouvel essai plus tard.",
    "ai_interrupted": "La connexion à Skul a été coupée. Nouvel essai plus tard.",
    "ai_too_large": "La réponse de Skul est trop volumineuse.",
    "ai_external_unconfirmed": (
        "« {host} » mène à une adresse hors du réseau local : rien n'a été envoyé à Skul."
    ),
}


def _unexpected() -> AiError:
    return AiError(
        "La réponse de Skul n'est pas celle attendue. Vérifiez l'adresse.",
        code="skul_unexpected_response",
    )


def _messages(raw: bytes, content_type: str) -> list[Any]:
    """The JSON-RPC messages of a response, sent as JSON or as server-sent events."""
    text = raw.decode("utf-8", errors="replace")
    try:
        if "text/event-stream" not in content_type:
            data = json.loads(text)
            return data if isinstance(data, list) else [data]
        return [
            json.loads(line[5:].strip())
            for line in text.splitlines()
            if line.startswith("data:") and line[5:].strip()
        ]
    except ValueError:
        raise _unexpected() from None


class Mcp:
    def __init__(self, url: str, token: str) -> None:
        self.url = url
        self.http = ModelClient(
            Connection(provider="openai", base_url=url, model="", context_tokens=0, api_key=token)
        )
        self.session: str | None = None
        self.version = PROTOCOL_VERSION
        self._id = 0

    async def _post(self, body: dict[str, Any]) -> tuple[int, httpx.Headers, bytes]:
        try:
            return await self._exchange(body)
        except AiError as exc:
            # The transport speaks of a model server: said again for Skul.
            if exc.code in TRANSPORT:
                raise AiError(
                    TRANSPORT[exc.code].format(host=host_of(self.url)),
                    code=exc.code.replace("ai_", "skul_"),
                    retryable=exc.retryable,
                ) from None
            raise

    async def _exchange(self, body: dict[str, Any]) -> tuple[int, httpx.Headers, bytes]:
        headers = {"Accept": "application/json, text/event-stream"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
            headers["MCP-Protocol-Version"] = self.version
        http = self.http
        async with http._bounded(QUICK_TIMEOUT_SECONDS * 3):
            async with http._open(
                "POST", self.url, body=body, headers=headers, read_timeout=QUICK_TIMEOUT_SECONDS * 3
            ) as response:
                raw = await http._read(response, MAX_JSON_BYTES)
                return response.status_code, response.headers, raw

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        self._id += 1
        status, headers, raw = await self._post(
            {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        )
        if status != 200:
            raise _error(status)
        answer = next(
            (
                item
                for item in _messages(raw, headers.get("content-type", ""))
                if isinstance(item, dict) and item.get("id") == self._id
            ),
            None,
        )
        if answer is None:
            raise _unexpected()
        if "error" in answer:
            code = answer["error"].get("code") if isinstance(answer["error"], dict) else None
            raise AiError(f"Skul a refusé l'appel (erreur {code}).", code="skul_protocol_error")
        if method == "initialize":
            self.session = headers.get("mcp-session-id")
            result = answer.get("result") or {}
            self.version = str(result.get("protocolVersion") or PROTOCOL_VERSION)[:20]
        return answer.get("result")

    async def open(self) -> None:
        await self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "transcribe", "version": "1"},
            },
        )
        status, _, _ = await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if status not in {200, 202}:
            raise _error(status)

    async def close(self) -> None:
        """End the session on the server; already gone is fine."""
        if not self.session:
            return
        with contextlib.suppress(AiError):
            async with self.http._bounded(QUICK_TIMEOUT_SECONDS):
                async with self.http._open(
                    "DELETE", self.url, headers={"Mcp-Session-Id": self.session}
                ):
                    pass
        self.session = None

    async def call(self, tool: str, arguments: dict[str, Any]) -> Any:
        """The value returned by a verb. A refusal of the vault raises its message."""
        if self.session is None:
            await self.open()
        result = await self._request("tools/call", {"name": tool, "arguments": arguments})
        if not isinstance(result, dict):
            raise _unexpected()
        if result.get("isError"):
            raise AiError(f"Skul n'a pas pu exécuter « {tool} ».", code="skul_tool_error")
        value = result.get("structuredContent")
        if isinstance(value, dict) and set(value) == {"result"}:
            value = value["result"]
        if value is None:
            content = result.get("content") or []
            text = content[0].get("text") if content and isinstance(content[0], dict) else None
            try:
                value = json.loads(text) if isinstance(text, str) else None
            except ValueError:
                value = text
        if isinstance(value, dict) and isinstance(value.get("refus"), str):
            # The rules of the vault: the message says what to change. Shown, never logged.
            retry = "Relire la page" in value["refus"]
            raise AiError(
                f"Skul a refusé : {value['refus'][:500]}", code="skul_rule", retryable=retry
            )
        return value


# ----------------------------------------------------------------------
# The note
# ----------------------------------------------------------------------
def _safe(text: str) -> str:
    """One line that cannot become a heading nor a link of the vault."""
    line = _one_line(text).replace("[[", "[ [").replace("]]", "] ]")
    return f"\\{line}" if line.startswith("#") else line


def note_title(record: Transcription) -> str:
    # obsidian-mcp refuses / \\ .. and a leading dot in a title.
    title = re.sub(r'[/\\<>:"|?*\x00-\x1f]', " ", _one_line(record.title)).replace("..", ".")
    title = " ".join(title.split()).lstrip(".").strip()[:150] or "Réunion"
    return f"{title} ({meeting_date(record):%Y-%m-%d})"


def link_title(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".md")


@dataclass(frozen=True)
class Note:
    title: str
    domain: str
    sections: dict[str, str]
    frontmatter: dict[str, Any]
    link_page: str | None

    def body(self) -> str:
        return f"# {self.title}\n\n" + "\n\n".join(
            f"## {heading}\n\n{text}" for heading, text in self.sections.items()
        ) + "\n"

    def fingerprint(self) -> str:
        data = json.dumps([self.body(), self.frontmatter, self.domain], sort_keys=True)
        return hashlib.sha256(data.encode("utf-8")).hexdigest()


def build_note(db: Session, transcription_id: str, url: str, folder: Folder) -> Note | None:
    """The report alone, or None while there is no report yet."""
    record, names, corrections = meeting(db, transcription_id)
    report = report_sections(db, transcription_id, corrections, _safe)
    if "Compte-rendu" not in report:
        return None
    about = [
        f"- Date : {meeting_date(record):%d/%m/%Y %H:%M}",
        f"- Durée : {_duration(record.duration_seconds)}",
    ]
    if names:
        about.append(f"- Participants : {', '.join(map(_safe, names))}")
    about.append(f"- Transcription : [Ouvrir dans Transcribe]({url})")
    if folder.skul_link:
        about.append(f"- Voir aussi : [[{link_title(folder.skul_link)}]]")
    return Note(
        title=note_title(record),
        domain=folder.skul_domain or "personal",
        sections={
            "Réunion": "\n".join(about),
            "Compte-rendu": "\n".join(report["Compte-rendu"]),
            "Décisions": "\n".join(report.get("Décisions") or ["Aucune décision relevée."]),
            "Actions": "\n".join(report.get("Actions") or ["Aucune action relevée."]),
        },
        frontmatter={"tags": list(folder.skul_tags or []), "status": "draft"},
        link_page=folder.skul_link,
    )


# ----------------------------------------------------------------------
# The queue
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class SkulPlan:
    version: int
    url: str
    # What the note must say, or None when it must be archived.
    note: Note | None
    path: str | None
    unchanged: bool


def skul_folder(db: Session, transcription_id: str) -> Folder | None:
    record = db.get(Transcription, transcription_id)
    if record is None or record.status != "completed":
        return None
    link = db.get(TranscriptionFolder, transcription_id)
    folder = db.get(Folder, link.folder_id) if link else None
    return folder if folder and folder.skul_enabled else None


class SkulSync(SyncQueue):
    model = SkulNote
    label = "Skul"

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        store: SkulSettings,
    ) -> None:
        super().__init__(settings, session_factory)
        self.store = store

    def _wanted(self, db: Session, transcription_id: str) -> bool:
        return skul_folder(db, transcription_id) is not None

    def _has_copy(self, row: Any) -> bool:
        return bool(row.path and not row.archived)

    def _plan(self, transcription_id: str) -> SkulPlan | None:
        with session_scope(self.session_factory) as db:
            row = db.get(SkulNote, transcription_id)
            if row is None or row.status != "pending":
                return None
            folder = skul_folder(db, transcription_id)
            if folder is None:
                # Out of Skul: its note, if any, is archived.
                path = row.path if not row.archived else None
                return SkulPlan(row.version, "", None, path, path is None)
            url = self.store.link_of(transcription_id)
            note = build_note(db, transcription_id, url, folder)
            # No report yet, or the same as the one in the vault: nothing to write.
            unchanged = note is None or (
                bool(row.path) and not row.archived and row.sent_hash == note.fingerprint()
            )
            return SkulPlan(row.version, url, note, row.path, unchanged)

    async def _sync(self, transcription_id: str, log: dict[str, Any]) -> None:
        plan = await asyncio.to_thread(self._plan, transcription_id)
        if plan is None:
            return
        if not plan.unchanged:
            client = await asyncio.to_thread(self.store.client)
            log["host"] = host_of(client.url)
            try:
                if plan.note is not None:
                    path = await self._write(client, plan.url, plan.note)
                    await asyncio.to_thread(self._sent, transcription_id, plan, path)
                    log["chars"] = len(plan.note.body())
                elif plan.path:
                    await self._archive(client, plan.path)
                    await asyncio.to_thread(self._archived, transcription_id)
            finally:
                await client.close()
        status = await asyncio.to_thread(self._done, transcription_id, plan.version)
        logger.info("Note Skul à jour", extra={**log, "status": status})

    @staticmethod
    async def _page(client: Mcp, path: str) -> dict[str, Any] | None:
        """The note at exactly this path: vault_get falls back on a search otherwise."""
        try:
            found = await client.call("vault_get", {"reference": path})
        except AiError as exc:
            if exc.code == "skul_rule":
                return None
            raise
        return found if isinstance(found, dict) and found.get("chemin") == path else None

    async def _write(self, client: Mcp, url: str, note: Note) -> str:
        if note.link_page and await self._page(client, note.link_page) is None:
            # vault_ingest would create an empty page for a link to nothing.
            raise AiError(
                f"La page « {note.link_page} » n'existe pas dans Skul : corrigez le lien du "
                "dossier.",
                code="skul_missing_link",
            )
        created = await client.call(
            "vault_ingest",
            {
                "source_url": url,
                "titre": note.title,
                "auteur_source": "Transcribe",
                "domaine": note.domain,
                "contenu": note.body(),
            },
        )
        if not isinstance(created, dict) or not isinstance(created.get("chemin"), str):
            raise _unexpected()
        operations: list[dict[str, Any]] = []
        if created.get("existe"):
            # Already ingested: the sections of Transcribe are replaced, the rest is kept.
            present = {str(title).strip() for title in created.get("sections") or []}
            operations = [
                {"op": "remplacer_section" if heading in present else "ajouter_section",
                 "titre": heading, "contenu": text}
                for heading, text in note.sections.items()
            ]
        operations.append({"op": "definir_frontmatter", "champs": note.frontmatter})
        await client.call(
            "vault_update",
            {
                "chemin": created["chemin"],
                "revision_lue": str(created.get("revision") or ""),
                "operations": operations,
            },
        )
        return created["chemin"][:500]

    async def _archive(self, client: Mcp, path: str) -> None:
        page = await self._page(client, path)
        if page is None:
            return  # removed by hand meanwhile
        await client.call(
            "vault_update",
            {
                "chemin": path,
                "revision_lue": str(page.get("revision") or ""),
                "operations": [{"op": "definir_frontmatter", "champs": {"status": "archived"}}],
            },
        )

    def _sent(self, transcription_id: str, plan: SkulPlan, path: str) -> None:
        assert plan.note is not None
        with session_scope(self.session_factory) as db:
            row = db.get_one(SkulNote, transcription_id)
            row.path = path
            row.archived = False
            row.sent_hash = plan.note.fingerprint()
            row.sent_at = utc_now()

    def _archived(self, transcription_id: str) -> None:
        with session_scope(self.session_factory) as db:
            row = db.get_one(SkulNote, transcription_id)
            row.archived = True
            row.sent_hash = None
            row.sent_at = utc_now()

    def _done(self, transcription_id: str, version: int) -> str:
        with session_scope(self.session_factory) as db:
            row = db.get_one(SkulNote, transcription_id)
            if row.version != version:
                return row.status  # changed meanwhile: already planned again
            row.sent_version = version
            if db.get(Transcription, transcription_id) is None and (row.archived or not row.path):
                db.delete(row)
                return "removed"
            row.status = "archived" if row.archived else "sent" if row.path else "none"
            row.attempts = 0
            row.error_message = None
            row.next_attempt_at = None
            return row.status
