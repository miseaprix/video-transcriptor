"""The real transcription pipeline: metadata, media prep, Whisper, persistence."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import delete
from sqlalchemy.orm import object_session

from ..config import Settings
from ..database import session_scope
from ..errors import AppError, MediaError, YouTubeError
from ..models import STAGE_PROGRESS, Segment, Transcription
from ..schemas import to_summary
from .engines import EngineError, EngineManager, SegmentResult
from . import history
from .events import EventBroker
from .media import (
    MediaInfo,
    build_transcript_text,
    extract_audio,
    generate_thumbnail,
    prepare_playback,
    probe_media,
    remove_path,
    write_srt,
)
from .segmentation import split_into_cues
from .youtube import download_video, fetch_video_metadata

logger = logging.getLogger(__name__)
# Shown on the page as well (VideoPlayer.tsx): keep both texts identical.
AUDIO_ONLY_NOTICE = "Vidéo indisponible depuis YouTube, transcription faite à partir du son"


class JobCancelled(Exception):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class JobTimer:
    """Monotonic durations of one job, for the logs only."""

    started: float = field(default_factory=time.perf_counter)
    stage_started: float | None = None
    stages: dict[str, float] = field(default_factory=dict)

    def start_stage(self) -> None:
        self.stage_started = time.perf_counter()

    def finish_stage(self, stage: str) -> float | None:
        if self.stage_started is None:
            return None
        elapsed = round(time.perf_counter() - self.stage_started, 2)
        self.stage_started = None
        self.stages[stage] = elapsed
        return elapsed

    def summary(self) -> dict[str, Any]:
        return {
            "total_seconds": round(time.perf_counter() - self.started, 2),
            "stage_seconds": dict(self.stages),
        }


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        session_factory: Any,
        engine: EngineManager,
        broker: EventBroker,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.engine = engine
        self.broker = broker
        self._timers: dict[str, JobTimer] = {}
        # Called with the identifier of each transcription which has just been completed.
        self.on_completed: Callable[[str], None] | None = None

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------
    def _mutate(
        self,
        transcription_id: str,
        mutator: Callable[[Transcription], None],
        *,
        publish: bool = True,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] | None = None
        with session_scope(self.session_factory) as db:
            record = db.get(Transcription, transcription_id)
            if record is None:
                return None
            mutator(record)
            record.updated_at = datetime.now(timezone.utc)
            db.flush()
            if publish:
                payload = to_summary(record).model_dump()
        if payload is not None:
            self.broker.publish(transcription_id, {"type": "progress", "transcription": payload})
        return payload

    @staticmethod
    def _append_event(
        record: Transcription,
        stage: str,
        status: str,
        message: str | None = None,
    ) -> None:
        at = _now_iso()
        record.stage_events = [
            *(record.stage_events or []),
            {"stage": stage, "status": status, "at": at, "message": message},
        ]
        if db := object_session(record):
            history.note_stage(db, record.id, stage, status, at, message)

    def _start_stage(self, transcription_id: str, stage: str, message: str | None = None) -> None:
        if timer := self._timers.get(transcription_id):
            timer.start_stage()

        def mutate(record: Transcription) -> None:
            record.stage = stage
            record.progress = STAGE_PROGRESS.get(stage, record.progress)
            record.status = "processing"
            self._append_event(record, stage, "running", message)

        self._mutate(transcription_id, mutate)
        logger.info("Étape démarrée", extra={"id": transcription_id, "stage": stage})

    def _finish_stage(self, transcription_id: str, stage: str, message: str | None = None) -> None:
        def mutate(record: Transcription) -> None:
            self._append_event(record, stage, "done", message)

        timer = self._timers.get(transcription_id)
        elapsed = timer.finish_stage(stage) if timer else None
        self._mutate(transcription_id, mutate)
        logger.info(
            "Étape terminée",
            extra={"id": transcription_id, "stage": stage, "duration_seconds": elapsed},
        )

    def _note(self, transcription_id: str, **values: Any) -> None:
        """Facts of the current attempt, for its history."""

        def mutate(record: Transcription) -> None:
            if db := object_session(record):
                history.note(db, record.id, **values)

        self._mutate(transcription_id, mutate, publish=False)

    def _set_fields(self, transcription_id: str, **fields: Any) -> None:
        def mutate(record: Transcription) -> None:
            for key, value in fields.items():
                setattr(record, key, value)

        self._mutate(transcription_id, mutate)

    def fail_job(self, transcription_id: str, message: str, *, code: str = "internal_error") -> None:
        failed_stage: str | None = None

        def mutate(record: Transcription) -> None:
            nonlocal failed_stage
            if record.status == "completed":
                return
            failed_stage = stage = record.stage if record.stage not in {"queued", "completed"} else "verifying"
            self._append_event(record, stage, "failed", message)
            self._append_event(record, "failed", "failed", message)
            record.status = "failed"
            record.stage = "failed"
            record.progress = 100
            record.error_message = message
            if db := object_session(record):
                history.close_attempt(db, record.id, "failed", code=code, message=message)

        self._mutate(transcription_id, mutate)
        timer = self._timers.get(transcription_id)
        if timer and failed_stage:
            timer.finish_stage(failed_stage)
        logger.error(
            "Job en échec",
            extra={
                "id": transcription_id,
                "code": code,
                "stage": failed_stage,
                "error": message,
                **(timer.summary() if timer else {}),
            },
        )

    @contextmanager
    def _heartbeat(self, transcription_id: str, audio_seconds: float) -> Iterator[Callable[[float], None]]:
        """Log a periodic sign of life while Whisper is running.

        The yielded callback receives the audio position really reached by the
        engine. An engine which cannot tell never calls it: only the elapsed
        time is logged then, never an estimate.
        """
        started = time.perf_counter()
        position: float | None = None
        stop = threading.Event()

        def report(seconds: float) -> None:
            nonlocal position
            position = min(max(0.0, seconds), audio_seconds)

        def beat() -> None:
            while not stop.wait(self.settings.transcription_heartbeat_seconds):
                progress = (
                    {}
                    if position is None
                    else {
                        "audio_position_seconds": round(position, 1),
                        "audio_percent": round(100 * position / audio_seconds, 1),
                    }
                )
                logger.info(
                    "Transcription en cours",
                    extra={
                        "id": transcription_id,
                        "elapsed_seconds": round(time.perf_counter() - started, 1),
                        "audio_seconds": round(audio_seconds, 1),
                        **progress,
                    },
                )

        thread = threading.Thread(target=beat, name="whisper-heartbeat", daemon=True)
        thread.start()
        try:
            yield report
        finally:
            stop.set()
            thread.join()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def process(
        self, transcription_id: str, cancel_event: threading.Event, trigger: str = "created"
    ) -> None:
        self._timers[transcription_id] = JobTimer()
        try:
            self._process(transcription_id, cancel_event, trigger)
        finally:
            self._timers.pop(transcription_id, None)

    def _process(self, transcription_id: str, cancel_event: threading.Event, trigger: str) -> None:
        with session_scope(self.session_factory) as db:
            record = db.get(Transcription, transcription_id)
            if record is None:
                logger.warning("Job introuvable", extra={"id": transcription_id})
                return
            if record.status == "completed":
                return
            history.open_attempt(db, transcription_id, trigger)
            source = record.source
            source_path = Path(record.source_path) if record.source_path else None
            source_url = record.source_url
            terms = list(record.vocabulary.requested) if record.vocabulary else []
            # Files finished by a previous run (relaunch, restart): reused when still whole.
            previous_playback = record.playback_path
            previous_audio = record.audio_path

        work_dir = self._work_dir(transcription_id)
        work_dir.mkdir(parents=True, exist_ok=True)
        audio_path: Path | None = None
        audio_ready = failed = False

        try:
            self._raise_if_cancelled(cancel_event)
            self._set_fields(transcription_id, status="processing", error_message=None)
            logger.info(
                "Démarrage du pipeline",
                extra={"id": transcription_id, "source": source},
            )

            if source == "youtube" and not _is_whole(source_path):
                source_path = self._download_youtube(
                    transcription_id, source_url or "", work_dir, cancel_event
                )
                self._note(transcription_id, files={"video": "made"})
            else:
                self._mark_receiving_done(transcription_id)
                if source == "youtube":
                    self._note(transcription_id, files={"video": "reused"})

            self._raise_if_cancelled(cancel_event)
            if source_path is None or not source_path.exists():
                raise MediaError(
                    "Le fichier source est introuvable. Importez à nouveau la vidéo.",
                    code="source_missing",
                )

            # ----------------------------------------------------------
            # Verification and browser-compatible playback
            # ----------------------------------------------------------
            self._start_stage(transcription_id, "verifying")
            info = probe_media(source_path)
            self._validate_media(info)
            self._raise_if_cancelled(cancel_event)

            thumbnail_path = (
                generate_thumbnail(source_path, work_dir / "thumbnail.jpg", info.duration)
                if info.has_video
                else None
            )
            self._set_fields(
                transcription_id,
                duration_seconds=info.duration,
                width=info.width,
                height=info.height,
                file_size=info.size,
                has_video=info.has_video,
                has_audio=info.has_audio,
                thumbnail_path=str(thumbnail_path) if thumbnail_path else None,
            )

            reused = _reusable(previous_playback, info.duration)
            if reused is not None:
                playback_path, converted = reused, False
                self._note(transcription_id, files={"playback": "reused"})
                logger.info("Version lisible réutilisée", extra={"id": transcription_id})
            else:
                # Recorded only once finished: a conversion cut short is never taken as whole.
                self._set_fields(transcription_id, playback_path=None)
                playback_path, converted, encoder = prepare_playback(source_path, work_dir, info)
                self._note(
                    transcription_id,
                    files={"playback": "made" if converted else "source"},
                    encoder=encoder,
                )
            self._set_fields(
                transcription_id,
                playback_path=str(playback_path),
                source_path=str(source_path),
            )
            logger.info(
                "Média vérifié",
                extra={
                    "id": transcription_id,
                    "duration": info.duration,
                    "converted": converted,
                    "video": info.video_codec,
                    "audio": info.audio_codec,
                },
            )
            self._finish_stage(transcription_id, "verifying")

            # ----------------------------------------------------------
            # Audio extraction
            # ----------------------------------------------------------
            self._raise_if_cancelled(cancel_event)
            self._start_stage(transcription_id, "preparing_audio")
            audio_path = _reusable(previous_audio, info.duration, bytes_per_second=WAV_BYTES_PER_SECOND)
            if audio_path is not None:
                self._note(transcription_id, files={"audio": "reused"})
                logger.info("Audio extrait réutilisé", extra={"id": transcription_id})
            else:
                self._set_fields(transcription_id, audio_path=None)
                audio_path = work_dir / "audio.wav"
                extract_audio(source_path, audio_path)
                self._set_fields(transcription_id, audio_path=str(audio_path))
                self._note(transcription_id, files={"audio": "made"})
            audio_ready = True
            self._finish_stage(transcription_id, "preparing_audio")

            # ----------------------------------------------------------
            # Whisper
            # ----------------------------------------------------------
            self._raise_if_cancelled(cancel_event)
            choice = self.engine.choose()
            self._note(transcription_id, engine=choice.label, model=choice.model)
            self._set_fields(
                transcription_id,
                engine=choice.label,
                model=choice.model,
                language_code=None,
                language_probability=None,
            )
            self._start_stage(
                transcription_id,
                "transcribing",
                f"{choice.label} · {choice.model}",
            )
            with self._heartbeat(transcription_id, info.duration) as report_position:
                result = self.engine.transcribe(
                    audio_path, vocabulary=terms, on_position=report_position
                )
            self._raise_if_cancelled(cancel_event)

            segments = split_into_cues(self._deduplicate_segments(result.segments))
            if not segments:
                raise EngineError("Aucun segment de parole exploitable n'a été produit.")
            logger.info(
                "Transcription terminée",
                extra={
                    "id": transcription_id,
                    "segments": len(segments),
                    "language": result.language,
                    "vocabulary_terms": len(result.vocabulary),
                    "vocabulary_ignored": len(terms) - len(result.vocabulary),
                },
            )
            self._finish_stage(transcription_id, "transcribing")

            # ----------------------------------------------------------
            # Persistence
            # ----------------------------------------------------------
            self._start_stage(transcription_id, "saving")
            srt_path = work_dir / "transcript.srt"
            write_srt(srt_path, segments)
            transcript_text = build_transcript_text(segments)
            self._save_result(
                transcription_id,
                segments=segments,
                transcript_text=transcript_text,
                srt_path=srt_path,
                language=result.language,
                language_probability=result.language_probability,
                vocabulary=result.vocabulary,
            )
            self._finish_stage(transcription_id, "saving")

            def complete(record: Transcription) -> None:
                self._append_event(record, "completed", "done")
                record.status = "completed"
                record.stage = "completed"
                record.progress = 100
                record.completed_at = datetime.now(timezone.utc)
                record.error_message = None
                record.audio_path = None
                if db := object_session(record):
                    history.close_attempt(db, record.id, "completed")

            self._mutate(transcription_id, complete)
            logger.info(
                "Job terminé",
                extra={
                    "id": transcription_id,
                    "audio_seconds": info.duration,
                    **self._timers[transcription_id].summary(),
                },
            )
            self.broker.publish(
                transcription_id,
                {"type": "completed", "transcription_id": transcription_id},
            )
            if self.on_completed is not None:
                try:
                    self.on_completed(transcription_id)
                except Exception:
                    logger.exception("Suite de la transcription impossible", extra={"id": transcription_id})

        except JobCancelled:
            logger.info("Job annulé", extra={"id": transcription_id})

            # Only a stop of the service cancels without deleting: it resumes at the next start.
            def stopped(record: Transcription) -> None:
                record.audio_path = None
                if db := object_session(record):
                    history.close_attempt(
                        db, record.id, "interrupted", message="Service arrêté pendant le traitement."
                    )

            self._mutate(transcription_id, stopped, publish=False)
        except (YouTubeError, MediaError, EngineError, AppError) as exc:
            failed = True
            message = exc.message if isinstance(exc, AppError) else str(exc)
            code = exc.code if isinstance(exc, AppError) else "transcription_failed"
            self.fail_job(transcription_id, message, code=code)
        except Exception:
            failed = True
            logger.exception("Erreur inattendue du pipeline", extra={"id": transcription_id})
            self.fail_job(
                transcription_id,
                "Une erreur interne est survenue pendant le traitement de la vidéo. "
                "Consultez les logs du serveur pour plus de détails.",
            )
        finally:
            # After a failure the extracted audio is kept: a relaunch starts again at Whisper.
            if not (failed and audio_ready):
                if audio_path is not None:
                    remove_path(audio_path)
                try:
                    self._mutate(
                        transcription_id,
                        lambda record: setattr(record, "audio_path", None),
                        publish=False,
                    )
                except Exception:
                    logger.debug("Nettoyage audio impossible", exc_info=True)

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------
    def _work_dir(self, transcription_id: str) -> Path:
        assert self.settings.media_dir is not None
        return self.settings.media_dir / "transcriptions" / transcription_id

    def _mark_receiving_done(self, transcription_id: str) -> None:
        def mutate(record: Transcription) -> None:
            events = list(record.stage_events or [])
            if not events or not any(
                event.get("stage") == "receiving" and event.get("status") == "done"
                for event in events
            ):
                self._append_event(record, "receiving", "done")
            if record.stage in {"queued", "receiving"}:
                record.stage = "verifying"

        self._mutate(transcription_id, mutate)

    def _download_youtube(
        self,
        transcription_id: str,
        source_url: str,
        work_dir: Path,
        cancel_event: threading.Event,
    ) -> Path:
        self._start_stage(transcription_id, "receiving", "Téléchargement via yt-dlp")
        # A download cut short (yt-dlp .part, empty file) is never resumed: start again.
        for stale in work_dir.glob("source.*"):
            remove_path(stale)
        try:
            video = fetch_video_metadata(source_url, self.settings)
            self._raise_if_cancelled(cancel_event)
            self._set_fields(
                transcription_id,
                title=video.title,
                source_url=video.canonical_url,
                duration_seconds=video.duration,
            )
            downloaded = download_video(video, work_dir, self.settings)
        except YouTubeError:
            raise
        except Exception as exc:
            raise YouTubeError(
                "Le téléchargement YouTube a échoué de manière inattendue.",
                code="youtube_error",
            ) from exc

        self._set_fields(
            transcription_id,
            source_path=str(downloaded.path),
            file_size=downloaded.path.stat().st_size,
            file_hash=None,
        )
        reason = downloaded.audio_only_reason
        self._finish_stage(
            transcription_id,
            "receiving",
            f"{AUDIO_ONLY_NOTICE} ({reason})" if reason else None,
        )
        logger.info(
            "Vidéo YouTube téléchargée",
            extra={"id": transcription_id, "path": downloaded.path.name, "audio_only": bool(reason)},
        )
        return downloaded.path

    def _validate_media(self, info: MediaInfo) -> None:
        # A YouTube source without video is the sound alone, downloaded when the video was refused.
        if not info.has_audio:
            raise MediaError(
                "Aucune piste audio n'a été détectée : la transcription est impossible.",
                code="audio_missing",
            )
        if info.size > self.settings.max_file_size_bytes:
            raise MediaError(
                f"Le fichier dépasse la limite de {self.settings.max_file_size_mb} Mo.",
                code="file_too_large",
            )
        if info.duration > self.settings.max_duration_seconds + 0.5:
            raise MediaError(
                f"La vidéo dure {info.duration / 60:.0f} minutes, au-delà de la limite de "
                f"{self.settings.max_duration_minutes} minutes.",
                code="duration_exceeded",
            )

    @staticmethod
    def _deduplicate_segments(segments: list[SegmentResult]) -> list[SegmentResult]:
        cleaned: list[SegmentResult] = []
        previous_text = ""
        for segment in segments:
            text = " ".join(segment.text.split())
            if not text or text == previous_text:
                continue
            cleaned.append(
                SegmentResult(
                    start=segment.start,
                    end=segment.end,
                    text=text,
                    words=segment.words,
                )
            )
            previous_text = text
        return cleaned

    def _save_result(
        self,
        transcription_id: str,
        *,
        segments: list[SegmentResult],
        transcript_text: str,
        srt_path: Path,
        language: str,
        language_probability: float | None,
        vocabulary: list[str],
    ) -> None:
        with session_scope(self.session_factory) as db:
            record = db.get(Transcription, transcription_id)
            if record is None:
                raise JobCancelled()
            db.execute(delete(Segment).where(Segment.transcription_id == transcription_id))
            for index, segment in enumerate(segments):
                words = _json_safe_words(segment.words)
                db.add(
                    Segment(
                        transcription_id=transcription_id,
                        index=index,
                        start_seconds=round(float(segment.start), 3),
                        end_seconds=round(float(segment.end), 3),
                        text=segment.text,
                        words=words,
                    )
                )
            if record.vocabulary is not None:
                record.vocabulary.used = vocabulary
            record.transcript_text = transcript_text
            record.segment_count = len(segments)
            record.language_code = language
            record.language_probability = language_probability
            record.srt_path = str(srt_path)
            record.stage = "saving"
            record.progress = STAGE_PROGRESS["saving"]
            record.updated_at = datetime.now(timezone.utc)
            db.flush()
            payload = to_summary(record).model_dump()
        self.broker.publish(transcription_id, {"type": "progress", "transcription": payload})

    @staticmethod
    def _raise_if_cancelled(cancel_event: threading.Event) -> None:
        if cancel_event.is_set():
            raise JobCancelled()


# 16 kHz mono 16-bit PCM, as written by extract_audio.
WAV_BYTES_PER_SECOND = 32_000


def _is_whole(path: Path | None) -> bool:
    return path is not None and path.is_file() and path.stat().st_size > 0


def _reusable(stored: str | None, duration: float, *, bytes_per_second: int = 0) -> Path | None:
    """A file a previous run recorded as finished, still readable and as long as the source."""
    path = Path(stored) if stored else None
    if not _is_whole(path):
        return None
    assert path is not None
    margin = max(1.0, duration * 0.02)
    if path.stat().st_size < bytes_per_second * (duration - margin):
        return None
    try:
        length = probe_media(path).duration
    except MediaError:
        return None
    return path if length >= duration - margin else None


def _json_safe_words(words: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not words:
        return None
    cleaned: list[dict[str, Any]] = []
    for word in words:
        try:
            probability = word.get("probability")
            cleaned.append(
                {
                    "word": str(word.get("word", "")),
                    "start": round(float(word.get("start", 0.0)), 3),
                    "end": round(float(word.get("end", 0.0)), 3),
                    "probability": float(probability) if probability is not None else None,
                }
            )
        except (TypeError, ValueError):
            continue
    return cleaned or None
