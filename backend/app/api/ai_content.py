"""Generated content of a transcription: report, actions and decisions, chat."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select

from ..database import session_scope
from ..errors import AppError
from ..models import (
    AiChat,
    AiChatMessage,
    AiCorrection,
    AiDocument,
    AiItem,
    AiJob,
    Segment,
    Transcription,
    TranscriptionVoices,
    utc_now,
)
from ..schemas import iso_utc
from ..services.ai.chat import MAX_QUESTION_CHARS
from ..services.ai.corrections import (
    Correction,
    Corrections,
    clean_term,
    other_number,
    split_owners,
    texts,
)
from ..services.ai.jobs import AiRunner, job_out, message_out
from ..services.ai.owners import proposed_owner
from ..services.ai.transcript import Transcript, load_transcript
from ..services.vocabulary import MAX_TERM_LENGTH
from .ai import require_json

router = APIRouter(
    prefix="/api/transcriptions/{transcription_id}/ai",
    tags=["ai"],
    dependencies=[Depends(require_json)],
)


# Content of a document which the interface does not need.
INTERNAL = {"voices", "named"}
MAX_CORRECTIONS = 100
MAX_ITEM_CHARS = 1_000
MAX_DETAIL_CHARS = 200


def _runner(request: Request) -> AiRunner:
    return request.app.state.ai_runner


def require_transcription(db: Any, transcription_id: str) -> None:
    if db.get(Transcription, transcription_id) is None:
        raise AppError("Cette transcription est introuvable.", status_code=404, code="not_found")


def _corrections(db: Any, transcription_id: str) -> Corrections:
    voices = db.get(TranscriptionVoices, transcription_id)
    return Corrections(
        [(row.old, row.new) for row in _correction_rows(db, transcription_id)],
        voices.names.values() if voices else (),
    )


def _correction_rows(db: Any, transcription_id: str) -> list[AiCorrection]:
    return list(
        db.scalars(
            select(AiCorrection)
            .where(AiCorrection.transcription_id == transcription_id)
            .order_by(AiCorrection.id)
        ).all()
    )


def _correction_out(row: AiCorrection) -> dict[str, Any]:
    return {"id": row.id, "old": row.old, "new": row.new}


def _document_out(
    document: AiDocument | None, voices: str, corrections: Corrections
) -> dict[str, Any] | None:
    if document is None:
        return None
    content = {key: value for key, value in document.content.items() if key not in INTERNAL}
    return {
        "content": corrections.content(content),
        # Made with other names, or before there were any. Nothing is generated again alone.
        "outdated": document.content.get("voices", "") != voices,
        "model": document.model,
        "parts": document.parts,
        "generated_at": iso_utc(document.generated_at),
    }


def _visible_items(db: Any, transcription_id: str) -> list[AiItem]:
    items = db.scalars(
        select(AiItem).where(AiItem.transcription_id == transcription_id, AiItem.deleted.is_(False))
    ).all()
    # Added by hand without a time: at the end, oldest first.
    return sorted(
        items,
        key=lambda item: (
            item.start_seconds is None,
            item.start_seconds or 0.0,
            item.created_at.timestamp(),
        ),
    )


def _item_out(
    item: AiItem,
    corrections: Corrections,
    transcript: Transcript | None = None,
    named: str | None = None,
) -> dict[str, Any]:
    """`named`: person given by the model, whose name is said with the action."""
    proposed, by_name = None, False
    if transcript and item.kind == "action" and item.owner is None and item.segment is not None:
        # A name which no voice has any more is not proposed.
        proposed = transcript.speaker(named)
        by_name = proposed is not None
        # With the words of the model: those of the corrections are not in the transcript.
        proposed = proposed or proposed_owner(transcript, item.segment, item.text)
    return {
        "id": item.id,
        "kind": item.kind,
        "text": corrections.text(item.text),
        "owner": corrections.owner(item.owner or "") or None,
        # Not an owner yet: it follows the names and the corrections until the user decides.
        "proposed_owner": proposed,
        "proposed_by_name": by_name,
        "due": corrections.text(item.due) if item.due else None,
        "start": item.start_seconds,
        "done": item.done,
        "modified": item.modified_at is not None,
    }


@router.get("")
def get_ai_state(transcription_id: str, request: Request) -> dict[str, Any]:
    configured = request.app.state.ai_settings.privacy().configured
    transcript = load_transcript(request.app.state.session_factory, transcription_id)
    voices = transcript.voices
    with session_scope(request.app.state.session_factory) as db:
        require_transcription(db, transcription_id)
        jobs = db.scalars(
            select(AiJob).where(
                AiJob.transcription_id == transcription_id, AiJob.target_id.is_(None)
            )
        ).all()
        actions = db.get(AiDocument, (transcription_id, "actions"))
        named = actions.content.get("named", {}) if actions else {}
        corrections = _corrections(db, transcription_id)
        return {
            "configured": configured,
            "jobs": {job.kind: job_out(job) for job in jobs},
            "summary": _document_out(
                db.get(AiDocument, (transcription_id, "summary")), voices, corrections
            ),
            "actions": _document_out(actions, voices, corrections),
            "corrections": [
                _correction_out(row) for row in _correction_rows(db, transcription_id)
            ],
            "chats": [_chat_out(chat) for chat in _chats(db, transcription_id)],
            "items": [
                _item_out(item, corrections, transcript if voices else None, named.get(item.id))
                for item in _visible_items(db, transcription_id)
            ],
        }


@router.post("/summary", status_code=202)
def generate_summary(transcription_id: str, request: Request) -> dict[str, Any]:
    return _runner(request).create(transcription_id, "summary")


@router.post("/jobs/{job_id}/cancel", status_code=202)
def cancel_job(transcription_id: str, job_id: str, request: Request) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        job = db.get(AiJob, job_id)
        if job is None or job.transcription_id != transcription_id:
            raise AppError("Cette génération est introuvable.", status_code=404, code="not_found")
    _runner(request).cancel(job_id)
    with session_scope(request.app.state.session_factory) as db:
        job = db.get(AiJob, job_id)
        return job_out(job) if job else {}


# ----------------------------------------------------------------------
# Actions and decisions
# ----------------------------------------------------------------------
class ActionsIn(BaseModel):
    # What to do with the changes of the user: refuse to decide, keep them, or drop them.
    existing: Literal["ask", "keep", "replace"] = "ask"


class ItemChanges(BaseModel):
    text: str | None = Field(default=None, max_length=MAX_ITEM_CHARS)
    # Several people are separated by commas.
    owner: str | None = Field(default=None, max_length=MAX_DETAIL_CHARS)
    due: str | None = Field(default=None, max_length=MAX_DETAIL_CHARS)
    done: bool | None = None

    @field_validator("text", "owner", "due")
    @classmethod
    def clean(cls, value: str | None) -> str | None:
        return " ".join(value.split()) if value is not None else None


class ItemIn(ItemChanges):
    kind: Literal["action", "decision"]
    start: float | None = Field(default=None, ge=0)


@router.post("/actions", status_code=202)
def generate_actions(
    transcription_id: str, payload: ActionsIn, request: Request
) -> dict[str, Any]:
    if payload.existing == "ask":
        with session_scope(request.app.state.session_factory) as db:
            modified = len(
                db.scalars(
                    select(AiItem.id).where(
                        AiItem.transcription_id == transcription_id,
                        AiItem.modified_at.is_not(None),
                    )
                ).all()
            )
        if modified:
            raise AppError(
                "Vous avez modifié cette liste. Choisissez quoi faire de vos modifications.",
                status_code=409,
                code="ai_items_modified",
                extra={"modified": modified},
            )
    return _runner(request).create(
        transcription_id, "actions", params={"existing": payload.existing}
    )


def _require_text(text: str | None) -> str:
    if not text:
        raise AppError("Le texte ne peut pas être vide.", status_code=422, code="empty_text")
    return text


@router.post("/items", status_code=201)
def add_item(transcription_id: str, payload: ItemIn, request: Request) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        require_transcription(db, transcription_id)
        segment = None
        if payload.start is not None:
            segment = db.scalar(
                select(Segment)
                .where(
                    Segment.transcription_id == transcription_id,
                    Segment.start_seconds <= payload.start,
                )
                .order_by(Segment.start_seconds.desc())
                .limit(1)
            )
        item = AiItem(
            id=str(uuid.uuid4()),
            transcription_id=transcription_id,
            kind=payload.kind,
            text=_require_text(payload.text),
            owner=payload.owner or "",
            due=payload.due or None,
            done=bool(payload.done),
            segment=segment.index if segment else None,
            start_seconds=segment.start_seconds if segment else None,
            modified_at=utc_now(),
        )
        db.add(item)
        db.flush()
        result = _item_out(item, _corrections(db, transcription_id))
    _content_changed(request, transcription_id)
    return result


def _get_item(db: Any, transcription_id: str, item_id: str) -> AiItem:
    item = db.get(AiItem, item_id)
    if item is None or item.deleted or item.transcription_id != transcription_id:
        raise AppError("Cet élément est introuvable.", status_code=404, code="not_found")
    return item


def _changed(request: Request, transcription_id: str) -> None:
    _runner(request).publish(transcription_id, {"type": "changed"})


def _content_changed(request: Request, transcription_id: str) -> None:
    """A change of what the copy in Open WebUI holds."""
    _changed(request, transcription_id)
    _runner(request).content_changed(transcription_id)


@router.patch("/items/{item_id}")
def update_item(
    transcription_id: str, item_id: str, payload: ItemChanges, request: Request
) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        item = _get_item(db, transcription_id, item_id)
        sent = payload.model_fields_set
        corrections = _corrections(db, transcription_id)
        if "text" in sent:
            text = _require_text(payload.text)
            item.text = corrections.stored(text, item.text, MAX_ITEM_CHARS)
        if "owner" in sent:
            owner = payload.owner or ""
            item.owner = corrections.stored(owner, item.owner or "", MAX_DETAIL_CHARS)
        if "due" in sent:
            due = payload.due or ""
            item.due = corrections.stored(due, item.due or "", MAX_DETAIL_CHARS) or None
        if payload.done is not None:
            item.done = payload.done
        item.modified_at = utc_now()
        db.flush()
        result = _item_out(item, _corrections(db, transcription_id))
    _content_changed(request, transcription_id)
    return result


@router.delete("/items/{item_id}", status_code=204)
def delete_item(transcription_id: str, item_id: str, request: Request) -> None:
    with session_scope(request.app.state.session_factory) as db:
        item = _get_item(db, transcription_id, item_id)
        item.deleted = True
        item.modified_at = utc_now()
    _content_changed(request, transcription_id)


# ----------------------------------------------------------------------
# Corrected terms
# ----------------------------------------------------------------------
class CorrectionIn(BaseModel):
    old: str = Field(max_length=MAX_TERM_LENGTH)
    new: str = Field(max_length=MAX_TERM_LENGTH)

    @field_validator("old", "new")
    @classmethod
    def clean(cls, value: str) -> str:
        return clean_term(value)


def _shown(db: Any, transcription_id: str) -> dict[str, list[str]]:
    """Every text the corrections apply to, as the user sees it now."""
    corrections = _corrections(db, transcription_id)
    summary = _document_out(db.get(AiDocument, (transcription_id, "summary")), "", corrections)
    shown = {"summary": list(texts(summary["content"])) if summary else []}
    for kind in ("action", "decision"):
        shown[kind] = [
            text
            for item in _visible_items(db, transcription_id)
            if item.kind == kind
            for out in [_item_out(item, corrections)]
            for text in (
                out["text"],
                out["due"] or "",
                *(n for n in split_owners(out["owner"] or "") if not corrections.is_voice(n)),
            )
        ]
    return shown


def _count(shown: dict[str, list[str]], old: str, new: str) -> dict[str, int]:
    correction = Correction(old, new)
    return {
        place: sum(correction.replace(text)[1] for text in found) for place, found in shown.items()
    }


def _check_correction(payload: CorrectionIn) -> None:
    for term in (payload.old, payload.new):
        if not any(char.isalnum() for char in term):
            raise AppError(
                "Indiquez le terme à corriger et le bon terme.",
                status_code=422,
                code="empty_text",
            )
    if payload.old == payload.new:
        raise AppError("Les deux termes sont identiques.", status_code=422, code="same_term")


@router.post("/corrections/preview")
def preview_correction(
    transcription_id: str, payload: CorrectionIn, request: Request
) -> dict[str, Any]:
    """What a correction would replace. Nothing changes."""
    _check_correction(payload)
    with session_scope(request.app.state.session_factory) as db:
        require_transcription(db, transcription_id)
        shown = _shown(db, transcription_id)
    counts = _count(shown, payload.old, payload.new)
    others = {term: _count(shown, term, "—") for term in other_number(payload.old)}
    return {
        "count": sum(counts.values()),
        "places": counts,
        # The plural is another word: the user decides.
        "others": [
            {"term": term, "count": total}
            for term, found in others.items()
            if (total := sum(found.values())) and term.casefold() != payload.new.casefold()
        ],
    }


@router.post("/corrections", status_code=201)
def add_correction(
    transcription_id: str, payload: CorrectionIn, request: Request
) -> dict[str, Any]:
    _check_correction(payload)
    with session_scope(request.app.state.session_factory) as db:
        require_transcription(db, transcription_id)
        if len(_correction_rows(db, transcription_id)) >= MAX_CORRECTIONS:
            raise AppError(
                f"Une transcription est limitée à {MAX_CORRECTIONS} corrections.",
                status_code=409,
                code="too_many_corrections",
            )
        if not any(_count(_shown(db, transcription_id), payload.old, payload.new).values()):
            raise AppError(
                "Ce terme n'apparaît ni dans le compte-rendu, ni dans les actions et décisions.",
                status_code=409,
                code="term_not_found",
            )
        row = AiCorrection(transcription_id=transcription_id, old=payload.old, new=payload.new)
        db.add(row)
        db.flush()
        result = _correction_out(row)
    _content_changed(request, transcription_id)
    return result


@router.delete("/corrections/{correction_id}", status_code=204)
def undo_correction(transcription_id: str, correction_id: int, request: Request) -> None:
    with session_scope(request.app.state.session_factory) as db:
        row = db.get(AiCorrection, correction_id)
        if row is None or row.transcription_id != transcription_id:
            raise AppError("Cette correction est introuvable.", status_code=404, code="not_found")
        db.delete(row)
    _content_changed(request, transcription_id)


# ----------------------------------------------------------------------
# Chat
# ----------------------------------------------------------------------
class QuestionIn(BaseModel):
    content: str = Field(max_length=MAX_QUESTION_CHARS)

    @field_validator("content")
    @classmethod
    def clean(cls, value: str) -> str:
        return value.strip()


class ChatTitleIn(BaseModel):
    title: str = Field(max_length=200)


def _chats(db: Any, transcription_id: str) -> list[AiChat]:
    return list(
        db.scalars(
            select(AiChat)
            .where(AiChat.transcription_id == transcription_id)
            .order_by(AiChat.updated_at.desc())
        ).all()
    )


def _chat_out(chat: AiChat) -> dict[str, Any]:
    return {"id": chat.id, "title": chat.title, "updated_at": iso_utc(chat.updated_at)}


def _get_chat(db: Any, transcription_id: str, chat_id: str) -> AiChat:
    chat = db.get(AiChat, chat_id)
    if chat is None or chat.transcription_id != transcription_id:
        raise AppError("Cette conversation est introuvable.", status_code=404, code="not_found")
    return chat


def _chat_detail(request: Request, transcription_id: str, chat_id: str) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        chat = _get_chat(db, transcription_id, chat_id)
        messages = db.scalars(
            select(AiChatMessage)
            .where(AiChatMessage.chat_id == chat_id)
            .order_by(AiChatMessage.position)
        ).all()
        job = db.scalar(select(AiJob).where(AiJob.target_id == chat_id))
        return {
            **_chat_out(chat),
            "messages": [message_out(message) for message in messages],
            "job": job_out(job) if job else None,
        }


def _question(payload: QuestionIn) -> str:
    if not payload.content:
        raise AppError("Écrivez une question.", status_code=422, code="empty_text")
    return payload.content


@router.post("/chats", status_code=202)
def start_chat(transcription_id: str, payload: QuestionIn, request: Request) -> dict[str, Any]:
    """Create a conversation with its first question."""
    chat_id = str(uuid.uuid4())
    _runner(request).ask(transcription_id, chat_id, _question(payload), new=True)
    _changed(request, transcription_id)
    return _chat_detail(request, transcription_id, chat_id)


@router.get("/chats/{chat_id}")
def get_chat(transcription_id: str, chat_id: str, request: Request) -> dict[str, Any]:
    return _chat_detail(request, transcription_id, chat_id)


@router.patch("/chats/{chat_id}")
def rename_chat(
    transcription_id: str, chat_id: str, payload: ChatTitleIn, request: Request
) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        chat = _get_chat(db, transcription_id, chat_id)
        chat.title = _require_text(" ".join(payload.title.split()))
        result = _chat_out(chat)
    _changed(request, transcription_id)
    return result


@router.delete("/chats/{chat_id}", status_code=204)
def delete_chat(transcription_id: str, chat_id: str, request: Request) -> None:
    with session_scope(request.app.state.session_factory) as db:
        _get_chat(db, transcription_id, chat_id)
    _runner(request).cancel_chat(chat_id)
    with session_scope(request.app.state.session_factory) as db:
        db.delete(_get_chat(db, transcription_id, chat_id))
        db.execute(delete(AiJob).where(AiJob.target_id == chat_id))
    _changed(request, transcription_id)


@router.post("/chats/{chat_id}/messages", status_code=202)
def ask(
    transcription_id: str, chat_id: str, payload: QuestionIn, request: Request
) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        _get_chat(db, transcription_id, chat_id)
    _runner(request).ask(transcription_id, chat_id, _question(payload), new=False)
    return _chat_detail(request, transcription_id, chat_id)


@router.post("/chats/{chat_id}/retry", status_code=202)
def retry_answer(transcription_id: str, chat_id: str, request: Request) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        _get_chat(db, transcription_id, chat_id)
    _runner(request).answer_again(transcription_id, chat_id)
    return _chat_detail(request, transcription_id, chat_id)


@router.post("/chats/{chat_id}/stop", status_code=202)
def stop_answer(transcription_id: str, chat_id: str, request: Request) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        _get_chat(db, transcription_id, chat_id)
    _runner(request).cancel_chat(chat_id)
    return _chat_detail(request, transcription_id, chat_id)
