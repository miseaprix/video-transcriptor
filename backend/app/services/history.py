"""History of a transcription: each processing attempt, each generated report.

The pipeline writes in the same transactions as `stage_events`, which stays the source of the
live view. An attempt left "running" by a stop of the service is closed as interrupted.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ..database import session_scope
from ..models import AiJob, Transcription, TranscriptionEvent, utc_now

logger = logging.getLogger(__name__)

PROCESSING = "processing"
SUMMARY = "summary"
# Markers of `stage_events` that are not stages of an attempt.
_NOT_STAGES = {"queued", "failed", "completed"}
RETRY_MESSAGE = "Relance demandée."


def _iso(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _next_number(db: Session, transcription_id: str, kind: str) -> int:
    latest = db.scalar(
        select(func.max(TranscriptionEvent.number)).where(
            TranscriptionEvent.transcription_id == transcription_id,
            TranscriptionEvent.kind == kind,
        )
    )
    return (latest or 0) + 1


def _running(db: Session, transcription_id: str) -> list[TranscriptionEvent]:
    return list(
        db.scalars(
            select(TranscriptionEvent).where(
                TranscriptionEvent.transcription_id == transcription_id,
                TranscriptionEvent.kind == PROCESSING,
                TranscriptionEvent.status == "running",
            )
        )
    )


def _apply_stage(
    stages: list[dict[str, Any]], stage: str, status: str, at: str, message: str | None
) -> None:
    if status == "running":
        stages.append(
            {"stage": stage, "status": "running", "started_at": at, "finished_at": None, "message": message}
        )
        return
    current = next(
        (item for item in reversed(stages) if item["stage"] == stage and item["status"] == "running"),
        None,
    )
    if current is None:  # finished without being seen starting: received upload, older data
        current = {"stage": stage, "started_at": None, "message": None}
        stages.append(current)
    current.update(status=status, finished_at=at)
    if message:
        current["message"] = message


def _end_stages(stages: list[dict[str, Any]], status: str, at: str) -> list[dict[str, Any]]:
    """A stage still running when the attempt ends shares its fate."""
    return [
        {**item, "status": status, "finished_at": at} if item["status"] == "running" else item
        for item in stages
    ]


def open_attempt(db: Session, transcription_id: str, trigger: str) -> None:
    close_attempt(db, transcription_id, "interrupted")
    db.add(
        TranscriptionEvent(
            transcription_id=transcription_id,
            kind=PROCESSING,
            number=_next_number(db, transcription_id, PROCESSING),
            trigger=trigger,
            status="running",
            details={"stages": [], "files": {}},
        )
    )
    db.flush()


def close_attempt(
    db: Session,
    transcription_id: str,
    status: str,
    *,
    code: str | None = None,
    message: str | None = None,
) -> None:
    now = utc_now()
    for attempt in _running(db, transcription_id):
        details = dict(attempt.details or {})
        details["stages"] = _end_stages(
            details.get("stages", []), "failed" if status == "failed" else status, _iso(now)
        )
        attempt.details = details
        attempt.status = status
        attempt.finished_at = now
        attempt.error_code = code
        attempt.error_message = message
        if status == "completed":
            attempt.stage = "completed"


def note_stage(db: Session, transcription_id: str, stage: str, status: str, at: str, message: str | None) -> None:
    if stage in _NOT_STAGES or status == "info":
        return
    for attempt in _running(db, transcription_id):
        details = dict(attempt.details or {})
        stages = [dict(item) for item in details.get("stages", [])]
        _apply_stage(stages, stage, status, at, message)
        details["stages"] = stages
        attempt.details = details
        attempt.stage = stage


def note(db: Session, transcription_id: str, *, files: dict[str, str] | None = None, **values: Any) -> None:
    """Engine, model, encoder, and which files were reused or made again."""
    for attempt in _running(db, transcription_id):
        details = {**(attempt.details or {}), **values}
        if files:
            details["files"] = {**details.get("files", {}), **files}
        attempt.details = details


def record_summary(db: Session, job: AiJob, status: str | None = None) -> None:
    db.add(
        TranscriptionEvent(
            transcription_id=job.transcription_id,
            kind=SUMMARY,
            number=_next_number(db, job.transcription_id, SUMMARY),
            trigger="user",
            status=status or job.status,
            error_code=job.error_code,
            error_message=job.error_message,
            details={"model": job.model},
            started_at=job.created_at,
            finished_at=job.finished_at or utc_now(),
        )
    )


# ----------------------------------------------------------------------
# Existing databases: one attempt per launch found in stage_events.
# ----------------------------------------------------------------------
def reconstruct(raw_events: list[Any] | None, created_at: datetime, active: bool) -> list[dict[str, Any]]:
    """Attempts guessed from the events: a relaunch or a restart opens the next one."""
    attempts: list[dict[str, Any]] = [{"trigger": "created", "started_at": created_at, "events": []}]
    for event in raw_events or []:
        if not isinstance(event, dict) or not isinstance(event.get("stage"), str):
            continue
        if event["stage"] == "queued" and event.get("status") == "info":
            trigger = "retry" if event.get("message") == RETRY_MESSAGE else "restart"
            attempts.append(
                {"trigger": trigger, "started_at": _parse(event.get("at")) or created_at, "events": []}
            )
        else:
            attempts[-1]["events"].append(event)

    result: list[dict[str, Any]] = []
    for position, attempt in enumerate(attempts, start=1):
        events = attempt["events"]
        stages: list[dict[str, Any]] = []
        details: dict[str, Any] = {"stages": stages, "files": {}, "reconstructed": True}
        failure: dict[str, Any] | None = None
        completed = False
        for event in events:
            stage, status = event["stage"], event.get("status")
            at, message = str(event.get("at") or ""), event.get("message")
            if stage == "completed" and status == "done":
                completed = True
            elif status == "failed":
                failure = {"stage": stage if stage != "failed" else (failure or {}).get("stage"), "message": message}
            if stage == "transcribing" and status == "running" and message and " · " in message:
                details["engine"], details["model"] = message.split(" · ", 1)
            if stage not in _NOT_STAGES and status in {"running", "done", "failed"}:
                _apply_stage(stages, stage, status, at, message if status == "failed" else None)
        last_at = _parse(events[-1].get("at")) if events else None
        if completed:
            status = "completed"
        elif failure:
            status = "failed"
        elif active and position == len(attempts):
            status = "running"
        else:
            status = "interrupted"
        if status not in {"running", "completed"}:
            details["stages"] = _end_stages(stages, "failed" if status == "failed" else status, _iso(last_at or attempt["started_at"]))
        last_stage = next((item["stage"] for item in reversed(stages)), None)
        result.append(
            {
                "trigger": attempt["trigger"],
                "status": status,
                "stage": "completed" if completed else (failure or {}).get("stage") or last_stage,
                "error_message": (failure or {}).get("message"),
                "details": details,
                "started_at": attempt["started_at"],
                "finished_at": None if status == "running" else (last_at or attempt["started_at"]),
            }
        )
    return result


def backfill(session_factory: sessionmaker[Session]) -> int:
    """Give a first history to the transcriptions made before it existed. Idempotent."""
    done = 0
    with session_scope(session_factory) as db:
        known = select(TranscriptionEvent.transcription_id).where(TranscriptionEvent.kind == PROCESSING)
        records = db.scalars(select(Transcription).where(Transcription.id.not_in(known)))
        for record in records:
            created = record.created_at if record.created_at.tzinfo else record.created_at.replace(tzinfo=timezone.utc)
            attempts = reconstruct(record.stage_events, created, record.status in {"queued", "processing"})
            for number, attempt in enumerate(attempts, start=1):
                db.add(TranscriptionEvent(transcription_id=record.id, kind=PROCESSING, number=number, **attempt))
            done += 1
    if done:
        logger.info("Historique reconstitué", extra={"transcriptions": done})
    return done
