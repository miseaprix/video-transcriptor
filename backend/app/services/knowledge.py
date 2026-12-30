"""What a folder sends elsewhere: its transcriptions to an Open WebUI knowledge base, and
their reports to Skul (see skul.py).

Every change bumps the version of a row; one task on the event loop per destination sends
what is behind, one row at a time.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..config import Settings
from ..database import session_scope
from ..models import (
    AiCorrection,
    AiDocument,
    AiItem,
    Folder,
    KnowledgeDocument,
    Segment,
    Transcription,
    TranscriptionFolder,
    TranscriptionVoices,
    utc_now,
)
from ..schemas import iso_utc
from .ai.corrections import Corrections
from .ai.errors import AiError
from .ai.network import host_of
from .ai.openwebui import OpenWebUI
from .ai.settings import AiSettingsStore
from .voices import labelled_turns, segment_words

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 8
MAX_RETRY_SECONDS = 3_600
MAX_SOURCES = 8
MAX_EXCERPT_CHARS = 300


def linked_folder(db: Session, transcription_id: str) -> Folder | None:
    link = db.get(TranscriptionFolder, transcription_id)
    folder = db.get(Folder, link.folder_id) if link else None
    return folder if folder and folder.linked else None


def _aware(value: datetime | None) -> datetime | None:
    # SQLite gives back naive values, written in UTC.
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def status_out(row: KnowledgeDocument | None) -> dict[str, Any] | None:
    if row is None or row.status == "none":
        return None
    return {
        "status": row.status,
        "error_message": row.error_message,
        "attempts": row.attempts,
        "sent_at": iso_utc(row.sent_at),
        "next_attempt_at": iso_utc(row.next_attempt_at),
    }


# ----------------------------------------------------------------------
# The document
# ----------------------------------------------------------------------
def _clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600:02d}:{whole % 3600 // 60:02d}:{whole % 60:02d}"


def _duration(seconds: float | None) -> str:
    if not seconds:
        return "inconnue"
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{max(minutes, 1)} min"


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def filename_of(record: Transcription) -> str:
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", record.title).strip(" .")[:120]
    created = _aware(record.created_at) or utc_now()
    return f"{title or 'Transcription'} ({created.astimezone():%Y-%m-%d}).md"


def meeting(db: Session, transcription_id: str) -> tuple[Transcription, list[str], Corrections]:
    """The transcription, the names of its speakers, and the corrections of the user."""
    record = db.get_one(Transcription, transcription_id)
    voices = db.get(TranscriptionVoices, transcription_id)
    names = [name for name in (voices.names.values() if voices else ()) if name]
    corrections = Corrections(
        [
            (row.old, row.new)
            for row in db.scalars(
                select(AiCorrection)
                .where(AiCorrection.transcription_id == transcription_id)
                .order_by(AiCorrection.id)
            )
        ],
        names,
    )
    return record, list(dict.fromkeys(map(_one_line, names))), corrections


def report_sections(
    db: Session,
    transcription_id: str,
    corrections: Corrections,
    clean: Callable[[str], str] = _one_line,
) -> dict[str, list[str]]:
    """The report, its decisions and its actions, as the lines of each Markdown section."""
    sections: dict[str, list[str]] = {}
    summary = db.get(AiDocument, (transcription_id, "summary"))
    if summary is not None:
        content = corrections.content(summary.content)
        lines = [clean(content.get("context", ""))]
        if content.get("key_points"):
            lines += ["", "### Points clés", ""]
            lines += [f"- {clean(point['text'])}" for point in content["key_points"]]
        for topic in content.get("topics", []):
            lines += ["", f"### {clean(topic['title'])}", "", clean(topic["summary"])]
        caveats = [point for kind in (content.get("caveats") or {}).values() for point in kind]
        if caveats:
            lines += ["", "### Points de vigilance", ""]
            lines += [f"- {clean(point['text'])}" for point in caveats]
        sections["Compte-rendu"] = lines

    items = db.scalars(
        select(AiItem)
        .where(AiItem.transcription_id == transcription_id, AiItem.deleted.is_(False))
        .order_by(AiItem.start_seconds, AiItem.created_at)
    ).all()
    for kind, heading in (("decision", "Décisions"), ("action", "Actions")):
        lines = []
        for item in (item for item in items if item.kind == kind):
            line = f"- {'[x] ' if kind == 'action' and item.done else ''}"
            line += clean(corrections.text(item.text))
            if item.owner:
                line += f" — Responsable : {clean(corrections.owner(item.owner))}"
            if item.due:
                line += f" — Échéance : {clean(corrections.text(item.due))}"
            lines.append(line)
        if lines:
            sections[heading] = lines
    return sections


def meeting_date(record: Transcription) -> datetime:
    return (_aware(record.created_at) or utc_now()).astimezone()


def build_document(db: Session, transcription_id: str) -> str:
    """Markdown read by Open WebUI: who, when, the report, then every timestamped line."""
    record, names, corrections = meeting(db, transcription_id)
    out = [
        f"# {_one_line(record.title)}",
        "",
        f"- Date : {meeting_date(record):%d/%m/%Y %H:%M}",
        f"- Durée : {_duration(record.duration_seconds)}",
    ]
    if names:
        out.append(f"- Intervenants : {', '.join(names)}")
    for heading, lines in report_sections(db, transcription_id, corrections).items():
        out += ["", f"## {heading}", "", *lines]

    voices = db.get(TranscriptionVoices, transcription_id)
    segments = db.scalars(
        select(Segment).where(Segment.transcription_id == transcription_id).order_by(Segment.index)
    ).all()
    turns = labelled_turns(voices, segment_words(segments)) if voices else {}
    out += ["", "## Transcription", ""]
    for segment in segments:
        said = " — ".join(f"{name} : {text}" for name, text in turns.get(segment.index, []) if text)
        text = _one_line(said or segment.text)
        if text:
            out.append(f"[{_clock(segment.start_seconds)}] {text}")
    return "\n".join(out).strip() + "\n"


def chat_sources(db: Session, raw: list[Any]) -> list[dict[str, Any]]:
    """The documents Open WebUI found, with the transcription each one is the copy of."""
    found: dict[str, dict[str, str]] = {}
    for source in raw[:50]:
        if not isinstance(source, dict):
            continue
        documents = source.get("document") if isinstance(source.get("document"), list) else []
        metadatas = source.get("metadata") if isinstance(source.get("metadata"), list) else []
        for index, meta in enumerate(metadatas):
            if not isinstance(meta, dict):
                continue
            file_id = str(meta.get("file_id") or "")[:100]
            name = _one_line(str(meta.get("name") or meta.get("source") or ""))[:300]
            key = file_id or name
            if not key or key in found:
                continue
            excerpt = documents[index] if index < len(documents) else ""
            found[key] = {
                "file_id": file_id,
                "name": name,
                "excerpt": _one_line(excerpt if isinstance(excerpt, str) else "")[:MAX_EXCERPT_CHARS],
            }
            if len(found) >= MAX_SOURCES:
                break
    ids = [item["file_id"] for item in found.values() if item["file_id"]]
    copies = dict(
        db.execute(
            select(KnowledgeDocument.file_id, KnowledgeDocument.transcription_id).where(
                KnowledgeDocument.file_id.in_(ids)
            )
        ).all()
    )
    titles = dict(
        db.execute(
            select(Transcription.id, Transcription.title).where(
                Transcription.id.in_(list(copies.values()))
            )
        ).all()
    )
    result = []
    for item in found.values():
        transcription_id = copies.get(item["file_id"])
        result.append(
            {
                "title": titles.get(transcription_id) or item["name"].removesuffix(".md") or "Document",
                "transcription_id": transcription_id if transcription_id in titles else None,
                "excerpt": item["excerpt"],
            }
        )
    return result


# ----------------------------------------------------------------------
# The queue
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class Plan:
    version: int
    # Where the copy must be, with what, or None when it must not be anywhere.
    target: tuple[str, str] | None
    filename: str
    text: str
    upload: bool


class SyncQueue:
    """A row per transcription, bumped by every change; one task sends what is behind.

    The row is the queue: it survives a restart, and a deleted transcription until what was
    sent for it is gone. Subclasses say what is wanted, and do the sending in `_sync`.
    """

    model: Any
    label = ""

    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = self._loop.create_task(self._run())

    async def shutdown(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    # ------------------------------------------------------------------
    # Commands, callable from any thread
    # ------------------------------------------------------------------
    def _wanted(self, db: Session, transcription_id: str) -> bool:
        raise NotImplementedError

    def _has_copy(self, row: Any) -> bool:
        raise NotImplementedError

    def touch(self, ids: Iterable[str], *, now: bool = False) -> None:
        """Send again what changed: a copy where it belongs, none where it does not."""
        delay = 0 if now else self.settings.knowledge_delay_seconds
        when = utc_now() + timedelta(seconds=delay)
        changed = False
        with session_scope(self.session_factory) as db:
            for transcription_id in dict.fromkeys(ids):
                row = db.get(self.model, transcription_id)
                wanted = self._wanted(db, transcription_id)
                if not wanted and (row is None or not self._has_copy(row)):
                    if row is not None:
                        row.status = "none"
                    continue
                if row is None:
                    row = self.model(transcription_id=transcription_id, version=0, sent_version=0)
                    db.add(row)
                row.version = (row.version or 0) + 1
                row.status = "pending"
                row.attempts = 0
                row.error_message = None
                row.next_attempt_at = when
                changed = True
        if changed:
            self._loop.call_soon_threadsafe(self._wake.set)

    def touch_folder(self, folder_id: str, *, now: bool = False) -> None:
        self.touch(self.members(folder_id), now=now)

    def members(self, folder_id: str) -> list[str]:
        with session_scope(self.session_factory) as db:
            return list(
                db.scalars(
                    select(TranscriptionFolder.transcription_id).where(
                        TranscriptionFolder.folder_id == folder_id
                    )
                ).all()
            )

    # ------------------------------------------------------------------
    # Execution, on the event loop
    # ------------------------------------------------------------------
    async def _run(self) -> None:
        while True:
            self._wake.clear()
            due, wait = await asyncio.to_thread(self._due)
            for transcription_id in due:
                await self._guarded(transcription_id)
            if due:
                continue
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(wait):
                    await self._wake.wait()

    def _due(self) -> tuple[list[str], float | None]:
        now = utc_now()
        with session_scope(self.session_factory) as db:
            rows = db.scalars(select(self.model).where(self.model.status == "pending")).all()
            times = {row.transcription_id: _aware(row.next_attempt_at) or now for row in rows}
        due = sorted((name for name, when in times.items() if when <= now), key=times.__getitem__)
        later = [(when - now).total_seconds() for when in times.values() if when > now]
        return due, min(later) if later else None

    async def _sync(self, transcription_id: str, log: dict[str, Any]) -> None:
        raise NotImplementedError

    async def _guarded(self, transcription_id: str) -> None:
        log: dict[str, Any] = {"id": transcription_id}
        try:
            await self._sync(transcription_id, log)
        except asyncio.CancelledError:
            raise
        except AiError as exc:
            await asyncio.to_thread(self._failed, transcription_id, exc)
            logger.warning(f"Envoi à {self.label} en échec", extra={**log, "code": exc.code})
        except Exception as exc:
            # The message of the exception could quote the transcript.
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            failure = AiError(
                "Une erreur interne a empêché l'envoi.", code="internal_error", retryable=True
            )
            await asyncio.to_thread(self._failed, transcription_id, failure)
            logger.error(
                f"Envoi à {self.label} en erreur",
                extra={
                    **log,
                    "error_type": type(exc).__name__,
                    "at": f"{frame.filename}:{frame.lineno}",
                },
            )

    def _failed(self, transcription_id: str, error: AiError) -> None:
        with session_scope(self.session_factory) as db:
            row = db.get(self.model, transcription_id)
            if row is None:
                return
            row.attempts += 1
            row.error_message = error.message
            if error.retryable and row.attempts < MAX_ATTEMPTS:
                delay = self.settings.knowledge_retry_seconds * 2 ** (row.attempts - 1)
                row.status = "pending"
                row.next_attempt_at = utc_now() + timedelta(seconds=min(delay, MAX_RETRY_SECONDS))
            else:
                row.status = "failed"
                row.next_attempt_at = None


class KnowledgeSync(SyncQueue):
    """Copies in Open WebUI. A new copy is added before the old one is deleted, so the base
    never lacks a meeting, and never holds two of it for long."""

    model = KnowledgeDocument
    label = "Open WebUI"

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        store: AiSettingsStore,
    ) -> None:
        super().__init__(settings, session_factory)
        self.store = store

    def _wanted(self, db: Session, transcription_id: str) -> bool:
        return self._target(db, transcription_id) is not None

    def _has_copy(self, row: Any) -> bool:
        return bool(row.file_id or row.stale)

    @staticmethod
    def _target(db: Session, transcription_id: str) -> tuple[str, str] | None:
        record = db.get(Transcription, transcription_id)
        if record is None or record.status != "completed":
            return None
        folder = linked_folder(db, transcription_id)
        return (str(folder.profile_id), str(folder.knowledge_id)) if folder else None

    def _plan(self, transcription_id: str) -> Plan | None:
        with session_scope(self.session_factory) as db:
            row = db.get(KnowledgeDocument, transcription_id)
            if row is None or row.status != "pending":
                return None
            target = self._target(db, transcription_id)
            upload = target is not None and (
                row.file_id is None
                or (row.profile_id, row.knowledge_id) != target
                or row.sent_version < row.version
            )
            filename = text = ""
            if upload:
                record = db.get_one(Transcription, transcription_id)
                filename, text = filename_of(record), build_document(db, transcription_id)
            return Plan(row.version, target, filename, text, upload)

    def _client(self, profile_id: str) -> OpenWebUI:
        return OpenWebUI(self.store.profile_connection(profile_id))

    async def _sync(self, transcription_id: str, log: dict[str, Any]) -> None:
        plan = await asyncio.to_thread(self._plan, transcription_id)
        if plan is None:
            return
        if plan.upload and plan.target is not None:
            profile_id, knowledge_id = plan.target
            client = await asyncio.to_thread(self._client, profile_id)
            log["host"] = host_of(client.root)
            file_id = await client.send(knowledge_id, plan.filename, plan.text)
            await asyncio.to_thread(self._sent, transcription_id, plan, file_id)
            log["chars"] = len(plan.text)
        elif plan.target is None:
            await asyncio.to_thread(self._retire, transcription_id)
        for old in await asyncio.to_thread(self._stale, transcription_id):
            client = await asyncio.to_thread(self._client, old["profile_id"])
            await client.delete(old["file_id"])
            await asyncio.to_thread(self._removed, transcription_id, old["file_id"])
        status = await asyncio.to_thread(self._done, transcription_id, plan.version)
        logger.info("Copie Open WebUI à jour", extra={**log, "status": status})

    def _sent(self, transcription_id: str, plan: Plan, file_id: str) -> None:
        assert plan.target is not None
        with session_scope(self.session_factory) as db:
            row = db.get_one(KnowledgeDocument, transcription_id)
            if row.file_id:
                row.stale = [*row.stale, {"profile_id": row.profile_id, "file_id": row.file_id}]
            row.profile_id, row.knowledge_id = plan.target
            row.file_id = file_id
            row.sent_version = plan.version
            row.sent_at = utc_now()

    def _retire(self, transcription_id: str) -> None:
        with session_scope(self.session_factory) as db:
            row = db.get_one(KnowledgeDocument, transcription_id)
            if row.file_id:
                row.stale = [*row.stale, {"profile_id": row.profile_id, "file_id": row.file_id}]
            row.profile_id = row.knowledge_id = row.file_id = None

    def _stale(self, transcription_id: str) -> list[dict[str, str]]:
        with session_scope(self.session_factory) as db:
            return list(db.get_one(KnowledgeDocument, transcription_id).stale)

    def _removed(self, transcription_id: str, file_id: str) -> None:
        with session_scope(self.session_factory) as db:
            row = db.get_one(KnowledgeDocument, transcription_id)
            row.stale = [item for item in row.stale if item["file_id"] != file_id]

    def _done(self, transcription_id: str, version: int) -> str:
        with session_scope(self.session_factory) as db:
            row = db.get_one(KnowledgeDocument, transcription_id)
            if row.version != version:
                # Changed during this run (moved, edited, deleted): already planned again,
                # whatever this run sent or removed.
                return row.status
            if row.file_id is None:
                if db.get(Transcription, transcription_id) is None:
                    db.delete(row)
                    return "removed"
                row.status = "none"
            else:
                row.status = "sent"
            row.attempts = 0
            row.error_message = None
            row.next_attempt_at = None
            return row.status


class Syncs:
    """Every place a transcription is sent to: a change concerns them all."""

    def __init__(self, openwebui: KnowledgeSync, skul: SyncQueue) -> None:
        self.openwebui = openwebui
        self.skul = skul
        self.queues = (openwebui, skul)

    def start(self) -> None:
        for queue in self.queues:
            queue.start()

    async def shutdown(self) -> None:
        for queue in self.queues:
            await queue.shutdown()

    def touch(self, ids: Iterable[str], *, now: bool = False) -> None:
        ids = list(ids)
        for queue in self.queues:
            queue.touch(ids, now=now)

    def touch_folder(self, folder_id: str, *, now: bool = False) -> None:
        self.touch(self.members(folder_id), now=now)

    def members(self, folder_id: str) -> list[str]:
        return self.openwebui.members(folder_id)
