"""Background pipeline execution and restart recovery."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import select

from ..config import Settings
from ..database import session_scope
from ..models import STAGE_PROGRESS, Transcription, utc_now
from ..schemas import to_summary
from . import history
from .events import EventBroker
from .pipeline import Pipeline

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)


def _restart_event(message: str) -> dict[str, str | None]:
    return {
        "stage": "queued",
        "status": "info",
        "at": utc_now().isoformat().replace("+00:00", "Z"),
        "message": message,
    }


class JobRunner:
    def __init__(
        self,
        settings: Settings,
        session_factory: "sessionmaker[Session]",
        pipeline: Pipeline,
        broker: EventBroker,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.pipeline = pipeline
        self.broker = broker
        self._executor = ThreadPoolExecutor(
            max_workers=settings.max_concurrent_jobs,
            thread_name_prefix="transcription",
        )
        self._cancel_events: dict[str, threading.Event] = {}
        self._futures: dict[str, object] = {}
        self._lock = threading.Lock()

    def submit(self, transcription_id: str, trigger: str = "created") -> None:
        """Run the pipeline; `trigger` (created, retry, restart) opens its attempt in the history."""
        cancel_event = threading.Event()
        with self._lock:
            existing = self._cancel_events.get(transcription_id)
            if existing is not None and not existing.is_set():
                return
            self._cancel_events[transcription_id] = cancel_event
        future = self._executor.submit(self._run, transcription_id, cancel_event, trigger)
        with self._lock:
            self._futures[transcription_id] = future

    def _run(self, transcription_id: str, cancel_event: threading.Event, trigger: str) -> None:
        try:
            self.pipeline.process(transcription_id, cancel_event, trigger)
        except Exception:
            logger.exception("Erreur non gérée du pipeline", extra={"id": transcription_id})
            try:
                self.pipeline.fail_job(
                    transcription_id,
                    "Une erreur interne est survenue pendant le traitement.",
                )
            except Exception:
                logger.exception(
                    "Impossible de marquer le job en erreur", extra={"id": transcription_id}
                )
        finally:
            with self._lock:
                self._futures.pop(transcription_id, None)
                self._cancel_events.pop(transcription_id, None)

    def is_running(self, transcription_id: str) -> bool:
        with self._lock:
            return transcription_id in self._cancel_events

    def cancel(self, transcription_id: str) -> None:
        with self._lock:
            event = self._cancel_events.get(transcription_id)
        if event is not None:
            event.set()

    def recover_pending(self) -> None:
        """Resume jobs interrupted by a backend restart."""
        resume_ids: list[str] = []
        failed_payloads: list[tuple[str, dict]] = []

        with session_scope(self.session_factory) as db:
            pending = list(
                db.scalars(
                    select(Transcription).where(
                        Transcription.status.in_(["queued", "processing"])
                    )
                ).all()
            )
            for record in pending:
                source_available = bool(
                    record.source_path and Path(record.source_path).exists()
                )
                if record.source == "youtube" or source_available:
                    record.status = "queued"
                    record.stage = "queued"
                    record.progress = 0
                    record.error_message = None
                    record.stage_events = list(record.stage_events or []) + [
                        _restart_event("Reprise après redémarrage du service.")
                    ]
                    history.close_attempt(
                        db, record.id, "interrupted", message="Le service a redémarré pendant le traitement."
                    )
                    resume_ids.append(record.id)
                    logger.info("Reprise d'un job", extra={"id": record.id})
                else:
                    message = (
                        "Le traitement a été interrompu par un redémarrage et le fichier "
                        "source est introuvable. Importez à nouveau la vidéo."
                    )
                    record.status = "failed"
                    record.stage = "failed"
                    record.progress = STAGE_PROGRESS.get("failed", 100)
                    record.error_message = message
                    record.stage_events = list(record.stage_events or []) + [
                        {
                            "stage": "failed",
                            "status": "failed",
                            "at": utc_now().isoformat().replace("+00:00", "Z"),
                            "message": message,
                        }
                    ]
                    history.close_attempt(
                        db, record.id, "interrupted", code="source_missing", message=message
                    )
                    failed_payloads.append((record.id, to_summary(record).model_dump()))

        for transcription_id in resume_ids:
            self.submit(transcription_id, "restart")
        for transcription_id, payload in failed_payloads:
            self.broker.publish(
                transcription_id, {"type": "progress", "transcription": payload}
            )

    def shutdown(self) -> None:
        with self._lock:
            for event in self._cancel_events.values():
                event.set()
            self._cancel_events.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)
