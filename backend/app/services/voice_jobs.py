"""Background separation of the voices: one at a time, in a process which can be killed."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update

from ..config import Settings
from ..database import session_scope
from ..errors import AppError
from ..models import Segment, Transcription, TranscriptionVoices
from . import voice_models
from .media import extract_audio, remove_path
from .voices import replace_turns, segment_words

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
WORKER = Path(__file__).with_name("voice_worker.py")
DEFAULT_PEOPLE = 4
# One person is often cut in several voices: easy to merge, when mixed voices are not.
EXTRA_VOICES = 2
FAILED = "La séparation des voix a échoué. La transcription n'a pas changé."


def new_row(transcription_id: str) -> TranscriptionVoices:
    """Nothing known yet. Explicit values: the defaults only apply once the row is saved."""
    return TranscriptionVoices(
        transcription_id=transcription_id,
        status="idle",
        progress=0,
        turns=[],
        names={},
        merged={},
        corrections=[],
        doubts={},
    )


class VoiceRunner:
    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]) -> None:
        self.settings = settings
        self.session_factory = session_factory
        # Held by every change of a row: the API and the worker thread both rewrite it.
        self.lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voices")
        self._process: subprocess.Popen[str] | None = None
        self._running: str | None = None
        self._stopping = False

    def _temporary(self) -> Path:
        assert self.settings.media_dir is not None
        return self.settings.media_dir / ".tmp"

    def recover(self) -> None:
        for path in self._temporary().glob("voices-*.wav"):
            remove_path(path)
        with session_scope(self.session_factory) as db:
            db.execute(
                update(TranscriptionVoices)
                .where(TranscriptionVoices.status.in_(ACTIVE))
                .values(
                    status="failed",
                    error_message=(
                        "La séparation des voix a été interrompue par un redémarrage. Relancez-la."
                    ),
                )
            )

    def start(self, transcription_id: str, people: int | None, replace: bool) -> None:
        assert self.settings.voice_models_dir is not None
        missing = voice_models.problem(self.settings.voice_models_dir)
        if missing:
            logger.error("Modèle de voix absent ou modifié", extra={"model": missing})
            raise AppError(
                "Les modèles qui distinguent les voix ne sont pas installés sur ce serveur.",
                status_code=503,
                code="voices_unavailable",
            )
        run_id = str(uuid.uuid4())
        with self.lock, session_scope(self.session_factory) as db:
            record = db.get(Transcription, transcription_id)
            if record is None:
                raise AppError(
                    "Cette transcription est introuvable.", status_code=404, code="not_found"
                )
            if record.status != "completed" or not record.segment_count:
                raise AppError(
                    "La transcription n'est pas terminée ou ne contient aucun texte.",
                    status_code=409,
                    code="transcript_not_ready",
                )
            row = db.get(TranscriptionVoices, transcription_id)
            if row is None:
                row = new_row(transcription_id)
                db.add(row)
            if row.status in ACTIVE:
                raise AppError(
                    "La séparation des voix est déjà en cours.",
                    status_code=409,
                    code="voices_busy",
                )
            if row.turns and (row.names or row.merged or row.corrections) and not replace:
                raise AppError(
                    "Relancer peut défaire des réunions de voix et des corrections.",
                    status_code=409,
                    code="voices_modified",
                )
            row.status, row.run_id, row.progress = "queued", run_id, 0
            row.people, row.error_message = people, None
        self._executor.submit(self._run, transcription_id, run_id)

    def cancel(self, transcription_id: str) -> None:
        with self.lock:
            with session_scope(self.session_factory) as db:
                row = db.get(TranscriptionVoices, transcription_id)
                if row is None or row.status not in ACTIVE:
                    return
                row.status = "cancelled"
                run_id = row.run_id
            if self._process is not None and self._running == run_id:
                self._process.kill()

    def shutdown(self) -> None:
        with self.lock:
            self._stopping = True
            if self._process is not None:
                self._process.kill()
        self._executor.shutdown(wait=True, cancel_futures=True)

    # ------------------------------------------------------------------
    # Worker thread
    # ------------------------------------------------------------------
    def _update(self, transcription_id: str, run_id: str, **values: Any) -> bool:
        """Change a run which is still active. False once cancelled, replaced or deleted."""
        with self.lock, session_scope(self.session_factory) as db:
            row = db.get(TranscriptionVoices, transcription_id)
            if self._stopping or row is None or row.run_id != run_id or row.status not in ACTIVE:
                return False
            for name, value in values.items():
                setattr(row, name, value)
            return True

    def _run(self, transcription_id: str, run_id: str) -> None:
        audio = self._temporary() / f"voices-{run_id}.wav"
        try:
            if not self._update(transcription_id, run_id, status="running"):
                return
            logger.info("Séparation des voix démarrée", extra={"id": transcription_id})
            with session_scope(self.session_factory) as db:
                record = db.get(Transcription, transcription_id)
                row = db.get(TranscriptionVoices, transcription_id)
                if record is None or row is None:
                    return
                source, duration = record.playback_path, record.duration_seconds or 0.0
                clusters = (row.people or DEFAULT_PEOPLE) + EXTRA_VOICES
            extract_audio(Path(source or ""), audio)
            turns = self._separate(transcription_id, run_id, audio, clusters, duration)
            if turns is None:
                return
            if not turns:
                raise AppError("Aucune voix n'a été trouvée dans cet enregistrement.")
            self._save(transcription_id, run_id, turns)
        except AppError as exc:
            self._update(transcription_id, run_id, status="failed", error_message=exc.message)
        except Exception:
            logger.exception("Séparation des voix en échec", extra={"id": transcription_id})
            self._update(transcription_id, run_id, status="failed", error_message=FAILED)
        finally:
            remove_path(audio)

    def _command(self, audio: Path, clusters: int) -> list[str]:
        assert self.settings.voice_models_dir is not None
        models = self.settings.voice_models_dir
        return [
            sys.executable,
            "-I",
            str(WORKER),
            str(audio),
            str(models / voice_models.SEGMENTATION),
            str(models / voice_models.EMBEDDING),
            str(clusters),
        ]

    def _separate(
        self, transcription_id: str, run_id: str, audio: Path, clusters: int, duration: float
    ) -> list[list[float]] | None:
        """Voice turns, or None when the run was cancelled."""
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors:
            with self.lock:
                if not self._update(transcription_id, run_id):
                    return None
                process = subprocess.Popen(
                    self._command(audio, clusters),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=errors,
                    text=True,
                )
                self._process, self._running = process, run_id
            expired = threading.Event()

            def expire() -> None:
                expired.set()
                process.kill()

            # Measured at a twentieth of the duration on a Mac: far above, for a small server.
            timer = threading.Timer(max(900.0, 3 * duration), expire)
            timer.start()
            turns: list[list[float]] | None = None
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    message = json.loads(line)
                    if "turns" in message:
                        turns = message["turns"]
                    else:
                        self._update(transcription_id, run_id, progress=int(message["progress"]))
                code = process.wait()
            finally:
                timer.cancel()
                process.kill()
                process.wait()
                with self.lock:
                    self._process = self._running = None
            if not self._update(transcription_id, run_id):
                return None
            if expired.is_set():
                raise AppError("La séparation des voix a pris trop de temps et a été arrêtée.")
            if code != 0 or turns is None:
                errors.seek(0)
                logger.error(
                    "Séparation des voix en échec",
                    extra={"id": transcription_id, "code": code, "stderr": errors.read()[-2000:]},
                )
                if code == -9:
                    raise AppError(
                        "La séparation des voix a été arrêtée par le système, "
                        "sans doute par manque de mémoire."
                    )
                raise AppError(FAILED)
            return turns

    def _save(self, transcription_id: str, run_id: str, turns: list[list[float]]) -> None:
        with self.lock, session_scope(self.session_factory) as db:
            row = db.get(TranscriptionVoices, transcription_id)
            if row is None or row.run_id != run_id or row.status not in ACTIVE:
                return
            segments = db.scalars(
                select(Segment)
                .where(Segment.transcription_id == transcription_id)
                .order_by(Segment.index)
            ).all()
            replace_turns(row, turns, segment_words(segments))
            row.status, row.progress = "completed", 100
        logger.info(
            "Séparation des voix terminée",
            extra={"id": transcription_id, "voices": len({turn[2] for turn in turns})},
        )
