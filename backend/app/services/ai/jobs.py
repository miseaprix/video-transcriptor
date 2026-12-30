"""Background AI generations: one at a time by default, persisted and cancellable."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select, update

from ...config import Settings
from ...database import session_scope
from ...models import (
    AiChat,
    AiChatMessage,
    AiChatSources,
    AiDocument,
    AiItem,
    AiJob,
    AppSetting,
    Transcription,
    utc_now,
)
from ...schemas import iso_utc
from .. import history
from ..events import EventBroker
from ..knowledge import Syncs, linked_folder
from .actions import extract_actions, merge_items
from .chat import LiveMessage, Turn, answer_question
from .client import Connection, ModelClient, connection_label
from .errors import AiError
from .settings import AiSettingsStore, Mode
from .summary import build_summary
from .transcript import Transcript, load_transcript

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
# Set once the actions of an older version have been marked as decided by the user.
OWNERS_KEY = "ai_owners_decided"


def ai_topic(transcription_id: str) -> str:
    return f"ai:{transcription_id}"


def job_out(job: AiJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "kind": job.kind,
        "target_id": job.target_id,
        "status": job.status,
        "phase": job.phase,
        "step": job.step,
        "total": job.total,
        "model": job.model,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "created_at": iso_utc(job.created_at),
        "finished_at": iso_utc(job.finished_at),
    }


def message_out(message: AiChatMessage) -> dict[str, Any]:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "status": message.status,
        "citations": message.citations,
        "sources": message.sources,
        "not_found": message.not_found,
        "skipped_messages": message.skipped_messages,
        "model": message.model,
        "error_message": message.error_message,
        "created_at": iso_utc(message.created_at),
    }


@dataclass
class JobContext:
    job_id: str
    transcription_id: str
    target_id: str | None
    params: dict[str, Any]
    client: ModelClient
    runner: AiRunner

    async def progress(self, phase: str, step: int = 0, total: int = 0) -> None:
        await asyncio.to_thread(
            self.runner.update_job, self.job_id, phase=phase, step=step, total=total
        )

    async def db[R](self, work: Callable[[Session], R]) -> R:
        def run() -> R:
            with session_scope(self.runner.session_factory) as db:
                return work(db)

        return await asyncio.to_thread(run)


Handler = Callable[[JobContext, Transcript], Awaitable[None]]


async def run_summary(ctx: JobContext, transcript: Transcript) -> None:
    content, parts = await build_summary(ctx, transcript)
    content["voices"] = transcript.voices
    model = ctx.client.connection.model
    await ctx.db(lambda db: save_document(db, ctx.transcription_id, "summary", content, model, parts))
    ctx.runner.content_changed(ctx.transcription_id)


async def run_actions(ctx: JobContext, transcript: Transcript) -> None:
    items, parts = await extract_actions(ctx, transcript)
    model = ctx.client.connection.model
    replace = ctx.params.get("existing") == "replace"

    def save(db: Session) -> None:
        job = db.get(AiJob, ctx.job_id)
        if job is None:
            return
        current = db.scalars(
            select(AiItem).where(AiItem.transcription_id == ctx.transcription_id)
        ).all()
        obsolete, added = merge_items(
            list(current), items, replace_before=job.created_at if replace else None
        )
        # Kept items keep their proposal.
        previous = db.get(AiDocument, (ctx.transcription_id, "actions"))
        named = dict(previous.content.get("named", {})) if previous else {}
        for item in obsolete:
            named.pop(item.id, None)
            db.delete(item)
        for item in added:
            row = AiItem(
                id=str(uuid.uuid4()), transcription_id=ctx.transcription_id, **item.columns()
            )
            db.add(row)
            if item.named:
                named[row.id] = item.named
        content = {"voices": transcript.voices, "named": named}
        save_document(db, ctx.transcription_id, "actions", content, model, parts)

    await ctx.db(save)
    ctx.runner.content_changed(ctx.transcription_id)


def _conversation(db: Session, chat_id: str, message_id: str) -> tuple[str, list[Turn]]:
    """The question to answer and the earlier exchanges which have an answer."""
    messages = db.scalars(
        select(AiChatMessage)
        .where(AiChatMessage.chat_id == chat_id)
        .order_by(AiChatMessage.position)
    ).all()
    pairs = list(zip(messages[::2], messages[1::2], strict=False))
    question = next(question.content for question, answer in pairs if answer.id == message_id)
    return question, [
        Turn(question.content, answer.content)
        for question, answer in pairs
        if answer.id != message_id and answer.content and answer.status != "failed"
    ]


async def run_chat(ctx: JobContext, transcript: Transcript) -> None:
    chat_id, message_id = str(ctx.target_id), ctx.params["message_id"]
    question, turns = await ctx.db(lambda db: _conversation(db, chat_id, message_id))
    live = LiveMessage(ctx, message_id)
    try:
        await answer_question(ctx, transcript, question, turns, live)
    except BaseException:
        # Stopped or cut: what was already written stays readable.
        await live.save(live.answer)
        raise


def save_document(
    db: Session, transcription_id: str, kind: str, content: dict[str, Any], model: str, parts: int
) -> None:
    db.merge(
        AiDocument(
            transcription_id=transcription_id,
            kind=kind,
            content=content,
            model=model,
            parts=parts,
            generated_at=utc_now(),
        )
    )


class AiRunner:
    """Runs jobs as tasks of the event loop, so that a cancellation is immediate."""

    handlers: dict[str, Handler] = {"summary": run_summary, "actions": run_actions, "chat": run_chat}

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        store: AiSettingsStore,
        broker: EventBroker,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.store = store
        self.broker = broker
        self._loop = asyncio.get_running_loop()
        self._slots = asyncio.Semaphore(settings.ai_max_concurrent_jobs)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._create_lock = threading.Lock()
        self._stopping = False
        self.knowledge: Syncs | None = None

    def content_changed(self, transcription_id: str) -> None:
        """The report, the actions or the decisions changed: their copies elsewhere too."""
        if self.knowledge is not None:
            self.knowledge.touch([transcription_id])

    def connection_for(self, transcription_id: str, kind: Mode) -> Connection:
        """The chat of a folder linked to Open WebUI uses its model and searches its base."""
        if kind == "chat":
            with session_scope(self.session_factory) as db:
                folder = linked_folder(db, transcription_id)
                chosen = folder and (folder.profile_id, folder.model, folder.knowledge_id)
            if chosen:
                return self.store.profile_connection(*chosen)
        return self.store.connection_for(kind)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def publish(self, transcription_id: str, payload: dict[str, Any]) -> None:
        self.broker.publish(ai_topic(transcription_id), payload)

    def update_job(self, job_id: str, **values: Any) -> None:
        """Change a job which is still active; a finished job never changes again."""
        with session_scope(self.session_factory) as db:
            job = db.get(AiJob, job_id)
            if job is None or job.status not in ACTIVE:
                return
            for name, value in values.items():
                setattr(job, name, value)
            if job.status not in ACTIVE:
                job.finished_at = utc_now()
                if job.kind == "summary":
                    history.record_summary(db, job)
            # An answer ends in the same transaction as its job.
            message = None
            if job.kind == "chat" and job.status not in ACTIVE:
                message = db.get(AiChatMessage, job.params["message_id"])
            if message is not None:
                message.status = job.status
                message.error_message = job.error_message
                message.model = job.model
            db.flush()
            transcription_id, payload = job.transcription_id, job_out(job)
            answer = message and {
                "type": "message",
                "chat_id": job.target_id,
                "message": message_out(message),
            }
        self.publish(transcription_id, {"type": "job", "job": payload})
        if answer:
            self.publish(transcription_id, answer)

    def publish_message(self, live: LiveMessage, db: Session | None) -> None:
        """Show an unfinished answer, and save it when a session is given."""
        answer = live.answer
        if db is not None:
            message = db.get(AiChatMessage, live.message_id)
            if message is None:
                return
            message.content = answer.content
            message.citations = answer.citations
            message.not_found = answer.not_found
            if answer.sources:
                message.source_list = AiChatSources(items=answer.sources)
            message.skipped_messages = live.skipped_messages
            db.flush()
            if message.status != "pending":  # stopped meanwhile
                self.publish(
                    live.ctx.transcription_id,
                    {
                        "type": "message",
                        "chat_id": live.ctx.target_id,
                        "message": message_out(message),
                    },
                )
                return
        self.publish(
            live.ctx.transcription_id,
            {
                "type": "answer",
                "chat_id": live.ctx.target_id,
                "message_id": live.message_id,
                "content": answer.content,
                "citations": answer.citations,
            },
        )

    def recover(self) -> None:
        """Nothing is resumed after a restart: the user decides whether to run it again."""
        message = "La génération a été interrompue par un redémarrage. Relancez-la."
        with session_scope(self.session_factory) as db:
            if db.get(AppSetting, OWNERS_KEY) is None:
                # Before owners were proposed, NULL also meant "cleared by the user".
                db.execute(
                    update(AiItem)
                    .where(AiItem.owner.is_(None), AiItem.modified_at.is_not(None))
                    .values(owner="")
                )
                db.add(AppSetting(key=OWNERS_KEY, value=True))
            db.execute(
                update(AiChatMessage)
                .where(AiChatMessage.status == "pending")
                .values(status="failed", error_message=message)
            )
            for job in db.scalars(
                select(AiJob).where(AiJob.status.in_(ACTIVE), AiJob.kind == "summary")
            ):
                job.error_code, job.error_message = "ai_restarted", message
                history.record_summary(db, job, "interrupted")
            db.flush()
            db.execute(
                update(AiJob)
                .where(AiJob.status.in_(ACTIVE))
                .values(
                    status="failed",
                    error_code="ai_restarted",
                    error_message=message,
                    finished_at=utc_now(),
                )
            )

    # ------------------------------------------------------------------
    # Commands, callable from any thread
    # ------------------------------------------------------------------
    def create(
        self,
        transcription_id: str,
        kind: Mode,
        *,
        target_id: str | None = None,
        params: dict[str, Any] | None = None,
        prepare: Callable[[Session], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Queue a generation, or return the one already active for the same target.

        `prepare` runs in the transaction which creates the job and completes its params.
        """
        connection = self.connection_for(transcription_id, kind)
        with self._create_lock, session_scope(self.session_factory) as db:
            record = db.get(Transcription, transcription_id)
            if record is None:
                raise AiError(
                    "Cette transcription est introuvable.", code="not_found", status_code=404
                )
            if record.status != "completed":
                raise AiError(
                    "La transcription n'est pas encore terminée.",
                    code="transcript_not_ready",
                    status_code=409,
                )
            if not record.segment_count and not record.transcript_text:
                raise AiError(
                    "Cette transcription ne contient aucun texte.",
                    code="ai_empty_transcript",
                    status_code=409,
                )
            same = (
                AiJob.transcription_id == transcription_id,
                AiJob.kind == kind,
                AiJob.target_id == target_id if target_id else AiJob.target_id.is_(None),
            )
            active = db.scalar(select(AiJob).where(*same, AiJob.status.in_(ACTIVE)))
            if active is not None:
                if prepare is not None:
                    raise AiError(
                        "Une génération est déjà en cours.", code="ai_busy", status_code=409
                    )
                return job_out(active)
            db.execute(delete(AiJob).where(*same))
            job = AiJob(
                id=str(uuid.uuid4()),
                transcription_id=transcription_id,
                kind=kind,
                target_id=target_id,
                params={**(params or {}), **(prepare(db) if prepare else {})},
                model=connection.model,
            )
            db.add(job)
            db.flush()
            payload = job_out(job)
        self.publish(transcription_id, {"type": "job", "job": payload})
        self._loop.call_soon_threadsafe(self._start, payload["id"], connection)
        return payload

    def cancel(self, job_id: str) -> None:
        self.update_job(job_id, status="cancelled")
        self._loop.call_soon_threadsafe(self._cancel_task, job_id)

    def cancel_chat(self, chat_id: str) -> None:
        with session_scope(self.session_factory) as db:
            job_id = db.scalar(
                select(AiJob.id).where(AiJob.target_id == chat_id, AiJob.status.in_(ACTIVE))
            )
        if job_id is not None:
            self.cancel(job_id)

    def ask(self, transcription_id: str, chat_id: str, question: str, *, new: bool) -> None:
        """Add a question, and the job which answers it, in one transaction."""

        def prepare(db: Session) -> dict[str, Any]:
            if new:
                title = question if len(question) <= 60 else question[:60].rsplit(" ", 1)[0] + "…"
                db.add(AiChat(id=chat_id, transcription_id=transcription_id, title=title))
                db.flush()
                position = 0
            else:
                last = db.scalar(
                    select(func.max(AiChatMessage.position)).where(AiChatMessage.chat_id == chat_id)
                )
                position = 0 if last is None else last + 1
                db.execute(
                    update(AiChat).where(AiChat.id == chat_id).values(updated_at=utc_now())
                )
            message_id = str(uuid.uuid4())
            db.add_all(
                [
                    AiChatMessage(
                        id=str(uuid.uuid4()),
                        chat_id=chat_id,
                        position=position,
                        role="user",
                        content=question,
                    ),
                    AiChatMessage(
                        id=message_id,
                        chat_id=chat_id,
                        position=position + 1,
                        role="assistant",
                        status="pending",
                    ),
                ]
            )
            return {"message_id": message_id}

        self.create(transcription_id, "chat", target_id=chat_id, prepare=prepare)

    def answer_again(self, transcription_id: str, chat_id: str) -> None:
        """Replace the last answer of a conversation."""

        def prepare(db: Session) -> dict[str, Any]:
            message = db.scalar(
                select(AiChatMessage)
                .where(AiChatMessage.chat_id == chat_id)
                .order_by(AiChatMessage.position.desc())
                .limit(1)
            )
            if message is None or message.role != "assistant":
                raise AiError("Aucune question à relancer.", code="not_found", status_code=404)
            message.status = "pending"
            message.content = ""
            message.citations = []
            message.source_list = None
            message.not_found = False
            message.error_message = None
            return {"message_id": message.id}

        self.create(transcription_id, "chat", target_id=chat_id, prepare=prepare)

    def cancel_all(self, transcription_id: str) -> None:
        with session_scope(self.session_factory) as db:
            ids = db.scalars(
                select(AiJob.id).where(
                    AiJob.transcription_id == transcription_id, AiJob.status.in_(ACTIVE)
                )
            ).all()
        for job_id in ids:
            self.cancel(job_id)

    # ------------------------------------------------------------------
    # Execution, on the event loop
    # ------------------------------------------------------------------
    def _start(self, job_id: str, connection: Connection) -> None:
        task = self._loop.create_task(self._run(job_id, connection))
        self._tasks[job_id] = task
        task.add_done_callback(lambda _task: self._tasks.pop(job_id, None))

    def _cancel_task(self, job_id: str) -> None:
        task = self._tasks.get(job_id)
        if task is not None:
            task.cancel()

    def _begin(self, job_id: str) -> tuple[str, str, str | None, dict[str, Any]] | None:
        self.update_job(job_id, status="running", phase="loading")
        with session_scope(self.session_factory) as db:
            job = db.get(AiJob, job_id)
            if job is None or job.status != "running":
                return None
            return job.transcription_id, job.kind, job.target_id, dict(job.params)

    async def _run(self, job_id: str, connection: Connection) -> None:
        """Run with the connection of the request, even if the settings changed while queued."""
        async with self._slots:
            found = await asyncio.to_thread(self._begin, job_id)
            if found is None:
                return
            transcription_id, kind, target_id, params = found
            started = time.perf_counter()
            log = {
                "id": transcription_id,
                "job_id": job_id,
                "kind": kind,
                "model": connection.model,
                "host": connection_label(connection),
            }
            client = ModelClient(
                connection,
                silence_timeout=self.settings.ai_silence_timeout_seconds,
                total_timeout=self.settings.ai_request_timeout_seconds,
            )
            try:
                transcript = await asyncio.to_thread(
                    load_transcript, self.session_factory, transcription_id
                )
                if not transcript.lines:
                    raise AiError(
                        "Cette transcription ne contient aucun texte.", code="ai_empty_transcript"
                    )
                logger.info("Génération IA démarrée", extra=log)
                context = JobContext(job_id, transcription_id, target_id, params, client, self)
                await self.handlers[kind](context, transcript)
                outcome: dict[str, Any] = {"status": "completed", "phase": "done"}
            except asyncio.CancelledError:
                if self._stopping:  # left active: recover() explains it at the next start
                    raise
                outcome = {"status": "cancelled"}
            except AiError as exc:
                outcome = {
                    "status": "failed",
                    "error_code": exc.code,
                    "error_message": exc.message,
                }
            except Exception as exc:
                # The message of the exception could quote generated or transcribed text.
                frame = traceback.extract_tb(exc.__traceback__)[-1]
                log |= {"error_type": type(exc).__name__, "at": f"{frame.filename}:{frame.lineno}"}
                outcome = {
                    "status": "failed",
                    "error_code": "internal_error",
                    "error_message": "Une erreur interne est survenue pendant la génération.",
                }
            self.update_job(job_id, **outcome)
            log |= {
                "status": outcome["status"],
                "duration_seconds": round(time.perf_counter() - started, 2),
                "calls": client.calls,
                "prompt_chars": client.prompt_chars,
                "output_chars": client.output_chars,
            }
            if outcome["status"] == "failed":
                logger.warning(
                    "Génération IA en échec", extra={**log, "code": outcome["error_code"]}
                )
            else:
                logger.info("Génération IA terminée", extra=log)
            await client.release()

    async def shutdown(self) -> None:
        self._stopping = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
