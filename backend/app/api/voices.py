"""Voices of a transcription: separation, names, merges and corrections."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from ..database import session_scope
from ..errors import AppError
from ..models import Segment, TranscriptionVoices
from ..services import voices
from ..services.voice_jobs import DEFAULT_PEOPLE, VoiceRunner, new_row
from .ai import require_json
from .ai_content import require_transcription

router = APIRouter(
    prefix="/api/transcriptions/{transcription_id}/voices",
    tags=["voices"],
    dependencies=[Depends(require_json)],
)

MAX_INDEX = 1_000_000


class SeparationIn(BaseModel):
    # Approximate, None when the user does not know.
    people: int | None = Field(default=None, ge=1, le=20)
    # The user accepts that merges and corrections may be lost.
    replace: bool = False


class NameIn(BaseModel):
    name: str = Field(max_length=voices.MAX_NAME)
    # The user accepts to merge with the person who already has this name.
    merge: bool = False

    @field_validator("name")
    @classmethod
    def clean(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value.isprintable():
            raise ValueError("caractères non autorisés")
        return value


class LinkIn(BaseModel):
    # None: take the voice back.
    person: int | None = Field(ge=1, le=MAX_INDEX)


class RangeIn(BaseModel):
    segment: int = Field(ge=0, le=MAX_INDEX)
    first: int = Field(ge=0, le=MAX_INDEX)
    last: int = Field(ge=0, le=MAX_INDEX)


class PassageIn(NameIn, RangeIn):
    scope: Literal["passage", "voice"] = "passage"


def _runner(request: Request) -> VoiceRunner:
    return request.app.state.voice_runner


def _segments(db: Any, transcription_id: str) -> dict[int, list[voices.Word]]:
    return voices.segment_words(
        db.scalars(
            select(Segment)
            .where(Segment.transcription_id == transcription_id)
            .order_by(Segment.index)
        )
    )


def _state(row: TranscriptionVoices, segments: dict[int, list[voices.Word]]) -> dict[str, Any]:
    return {
        "status": row.status,
        "progress": row.progress,
        "error_message": row.error_message,
        "requested": row.people,
        "default_people": DEFAULT_PEOPLE,
        "separated": bool(row.turns),
        "people": voices.people_out(row),
        "segments": voices.passages(row, segments),
        # What "copy" copies, null when there is no speaker to show.
        "text": voices.speaker_text(voices.labelled_turns(row, segments)) or None,
    }


@router.get("")
def get_voices(transcription_id: str, request: Request) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        require_transcription(db, transcription_id)
        row = db.get(TranscriptionVoices, transcription_id) or new_row(transcription_id)
        return _state(row, _segments(db, transcription_id))


@router.post("", status_code=202)
def separate(transcription_id: str, payload: SeparationIn, request: Request) -> dict[str, Any]:
    _runner(request).start(transcription_id, payload.people, payload.replace)
    return get_voices(transcription_id, request)


@router.post("/cancel", status_code=202)
def cancel(transcription_id: str, request: Request) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        require_transcription(db, transcription_id)
    _runner(request).cancel(transcription_id)
    return get_voices(transcription_id, request)


def _change(
    request: Request,
    transcription_id: str,
    work: Callable[[TranscriptionVoices, dict[int, list[voices.Word]]], None],
) -> dict[str, Any]:
    with _runner(request).lock, session_scope(request.app.state.session_factory) as db:
        require_transcription(db, transcription_id)
        row = db.get(TranscriptionVoices, transcription_id)
        if row is None:
            row = new_row(transcription_id)
            db.add(row)
        segments = _segments(db, transcription_id)
        work(row, segments)
        return _state(row, segments)


@router.put("/people/{person}/name")
def name_person(
    transcription_id: str, person: int, payload: NameIn, request: Request
) -> dict[str, Any]:
    return _change(
        request,
        transcription_id,
        lambda row, _segments: voices.rename(
            row, voices.require_person(row, person), payload.name, payload.merge
        ),
    )


@router.put("/people/{person}/same-as")
def same_person(
    transcription_id: str, person: int, payload: LinkIn, request: Request
) -> dict[str, Any]:
    def work(row: TranscriptionVoices, _segments: object) -> None:
        voices.require_person(row, person)
        if payload.person is None:
            voices.unlink(row, person)
        else:
            voices.link(row, person, voices.require_person(row, payload.person))

    return _change(request, transcription_id, work)


def _check_range(payload: RangeIn, segments: dict[int, list[voices.Word]]) -> None:
    words = segments.get(payload.segment)
    if words is None or not payload.first <= payload.last < len(words):
        raise AppError("Ce passage est introuvable.", status_code=404, code="not_found")


@router.put("/passages")
def name_passage(
    transcription_id: str, payload: PassageIn, request: Request
) -> dict[str, Any]:
    """Name the speaker of a passage: everywhere this voice speaks, or here only."""

    def work(row: TranscriptionVoices, segments: dict[int, list[voices.Word]]) -> None:
        _check_range(payload, segments)
        if not payload.name:
            raise AppError("Saisissez un nom.", status_code=422, code="empty_text")
        if payload.scope == "passage":
            voices.correct(row, payload.segment, payload.first, payload.last, payload.name)
            return
        lines = voices.passages(row, segments)[payload.segment]
        voice = next(line["voice"] for line in lines if line["last"] >= payload.first)
        if voice == voices.UNKNOWN:
            raise AppError(
                "Aucune voix n'est reconnue ici : nommez seulement ce passage.",
                status_code=409,
                code="voices_no_voice",
            )
        voices.rename(row, voice, payload.name, payload.merge)
        # The passage follows its voice again.
        voices.correct(row, payload.segment, payload.first, payload.last, None)

    return _change(request, transcription_id, work)


@router.post("/passages/reset")
def reset_passage(transcription_id: str, payload: RangeIn, request: Request) -> dict[str, Any]:
    """Back to the automatic choice."""

    def work(row: TranscriptionVoices, segments: dict[int, list[voices.Word]]) -> None:
        _check_range(payload, segments)
        voices.correct(row, payload.segment, payload.first, payload.last, None)

    return _change(request, transcription_id, work)
