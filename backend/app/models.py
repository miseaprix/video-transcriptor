"""Database models for transcriptions and their timestamped segments."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Transcription(Base):
    __tablename__ = "transcriptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="upload")
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    file_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    stage: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    stage_events: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)

    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    has_video: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    has_audio: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    source_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    playback_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumbnail_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    srt_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    language_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    language_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    engine: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    transcript_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    segments: Mapped[list["Segment"]] = relationship(
        back_populates="transcription",
        cascade="all, delete-orphan",
        order_by="Segment.index",
        passive_deletes=True,
    )
    vocabulary: Mapped["TranscriptionVocabulary | None"] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    folder_link: Mapped["TranscriptionFolder | None"] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )

    @property
    def folder_id(self) -> str | None:
        return self.folder_link.folder_id if self.folder_link else None

    __table_args__ = (
        Index("ix_transcriptions_search", "title", "transcript_text"),
        Index("ix_transcriptions_status_created", "status", "created_at"),
    )


class Segment(Base):
    __tablename__ = "segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transcription_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("transcriptions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    words: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)

    transcription: Mapped[Transcription] = relationship(back_populates="segments")

    __table_args__ = (UniqueConstraint("transcription_id", "index", name="uq_segment_index"),)


# The tables below are separate on purpose: there is no migration tool, and
# create_all() adds missing tables to an existing database but never columns.
class TranscriptionVocabulary(Base):
    __tablename__ = "transcription_vocabularies"

    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), primary_key=True
    )
    requested: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    # Terms really sent to the engine; NULL until the transcription has run.
    used: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class AiJob(Base):
    """One background generation. Finished jobs are kept until the next of their kind."""

    __tablename__ = "ai_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # Chat session, for the kind "chat".
    target_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    phase: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model: Mapped[str] = mapped_column(String(255), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AiDocument(Base):
    """Latest successful result of a kind of generation."""

    __tablename__ = "ai_documents"

    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    model: Mapped[str] = mapped_column(String(255), nullable=False)
    # Number of parts the transcript was read in.
    parts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AiItem(Base):
    """An action or a decision, generated then possibly corrected by the user."""

    __tablename__ = "ai_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # Several people are separated by commas. Empty when the user wants nobody; NULL when nothing
    # was said, so one may be proposed.
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    due: Mapped[str | None] = mapped_column(String(200), nullable=True)
    segment: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Set by any change of the user; NULL for an untouched generated item.
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Kept, hidden, so that a new generation does not bring back what the user removed.
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AiCorrection(Base):
    """A term to replace wherever the report, the actions and the decisions are shown."""

    __tablename__ = "ai_corrections"

    # Corrections are applied in this order: a later one sees the result of the others.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    old: Mapped[str] = mapped_column(String(80), nullable=False)
    new: Mapped[str] = mapped_column(String(80), nullable=False)


class AiChat(Base):
    __tablename__ = "ai_chats"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AiChatMessage(Base):
    __tablename__ = "ai_chat_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    chat_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ai_chats.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # "pending" while the answer is written, then the final status of its job.
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="completed")
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    # The model declared that the transcript does not hold the answer.
    not_found: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Older messages left out because they did not fit the context.
    skipped_messages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    source_list: Mapped["AiChatSources | None"] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )

    @property
    def sources(self) -> list[dict[str, Any]]:
        return self.source_list.items if self.source_list else []

    __table_args__ = (UniqueConstraint("chat_id", "position", name="uq_ai_chat_position"),)


class AiChatSources(Base):
    """Documents of the folder which Open WebUI found for an answer."""

    __tablename__ = "ai_chat_sources"

    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ai_chat_messages.id", ondelete="CASCADE"), primary_key=True
    )
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)


class Folder(Base):
    """A group of transcriptions, possibly linked to an Open WebUI knowledge base."""

    __tablename__ = "folders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    # AI profile which leads to Open WebUI: its address and its key are used.
    profile_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    knowledge_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    knowledge_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Model of Open WebUI for the chat of the transcriptions of this folder.
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Skul: the report of each transcription, as a note of the vault.
    skul_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    skul_domain: Mapped[str | None] = mapped_column(String(40), nullable=True)
    skul_tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # Existing page of the vault the notes link to, by its path.
    skul_link: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    @property
    def linked(self) -> bool:
        return bool(self.profile_id and self.knowledge_id)


class TranscriptionFolder(Base):
    __tablename__ = "transcription_folders"

    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), primary_key=True
    )
    folder_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("folders.id", ondelete="CASCADE"), nullable=False, index=True
    )


class KnowledgeDocument(Base):
    """The copy of a transcription in Open WebUI, and what remains to be done about it.

    No foreign key: the row outlives a deleted transcription until its copy is removed.
    """

    __tablename__ = "knowledge_documents"

    transcription_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # Bumped by every change to send; `sent_version` is the one now in the base.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Where the current copy is.
    profile_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    knowledge_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    file_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Older copies still to delete: [{"profile_id", "file_id"}].
    stale: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False, default=list)
    # "pending", "sent", "failed" or "none" (nothing to send).
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SkulNote(Base):
    """The note of a report in Skul, and what remains to be done about it.

    No foreign key: when the transcription is deleted, the row stays until its note is archived.
    """

    __tablename__ = "skul_notes"

    transcription_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Path of the note in the vault, once created.
    path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Fingerprint of what was last written: nothing is written again when it has not changed.
    sent_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TranscriptionVoices(Base):
    """Who speaks: the latest separation of the voices and what the user said about it.

    Segments never change. A person is an integer: 0 is the unknown speaker, 1..N the voices
    found in the audio, 1000 and more the people the user named without any voice.
    """

    __tablename__ = "transcription_voices"

    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), primary_key=True
    )
    # State of the latest run; a failed or cancelled one leaves the results below untouched.
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="idle")
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    people: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # [[start, end, voice]], empty until the first separation.
    turns: Mapped[list[list[float]]] = mapped_column(JSON, nullable=False, default=list)
    # {person: name}: the only place where a name is stored.
    names: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    # {person: person}: "same person as" links, removed one by one to undo.
    merged: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False, default=dict)
    # [[segment, first word, last word, person, before separation]]
    corrections: Mapped[list[list[Any]]] = mapped_column(JSON, nullable=False, default=list)
    # {voice: [person]}: voices left unnamed because the user gave them several names.
    doubts: Mapped[dict[str, list[int]]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class TranscriptionEvent(Base):
    """One entry of the history of a transcription: a processing attempt, a generated report…

    A new kind (voices identified, terms corrected…) is only a new value of `kind`; what is
    proper to it goes in `details`.
    """

    __tablename__ = "transcription_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transcription_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transcriptions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # "processing" (one attempt of the pipeline) or "summary".
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    # 1, 2, 3… within the kind: "Tentative 2".
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    # What started it: "created", "retry", "restart" (processing), "user" (summary).
    trigger: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # running, completed, failed, cancelled, interrupted.
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    # Last stage reached: where it failed or stopped.
    stage: Mapped[str | None] = mapped_column(String(30), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # processing: stages [{stage, status, started_at, finished_at, message}], files {name: reused
    # or made}, engine, model, encoder, reconstructed. summary: model.
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("transcription_id", "kind", "number", name="uq_transcription_event"),
    )


# Canonical pipeline stages. They are shared by the API, frontend, and recovery code.
PIPELINE_STAGES = (
    "receiving",
    "verifying",
    "preparing_audio",
    "transcribing",
    "saving",
    "completed",
)

STAGE_PROGRESS = {
    "queued": 0,
    "receiving": 8,
    "verifying": 18,
    "preparing_audio": 32,
    "transcribing": 48,
    "saving": 90,
    "completed": 100,
    "failed": 100,
}
