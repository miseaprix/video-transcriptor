"""Pydantic schemas and ORM serialisation helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .config import Settings
from .models import Segment, Transcription, TranscriptionEvent
from .services.ai.settings import AiPrivacy


class StageEvent(BaseModel):
    stage: str
    status: Literal["running", "done", "failed", "info"]
    at: str
    message: str | None = None


class SegmentOut(BaseModel):
    index: int
    start: float
    end: float
    text: str
    words: list[dict[str, Any]] | None = None


class TranscriptionSummary(BaseModel):
    id: str
    title: str
    original_filename: str | None = None
    source: Literal["upload", "youtube"]
    source_url: str | None = None
    status: Literal["queued", "processing", "completed", "failed"]
    stage: str
    progress: int
    error_message: str | None = None
    stage_events: list[StageEvent] = Field(default_factory=list)
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    file_size: int | None = None
    has_video: bool = True
    has_audio: bool = True
    language_code: str | None = None
    language_probability: float | None = None
    engine: str | None = None
    model: str | None = None
    segment_count: int = 0
    created_at: str
    updated_at: str
    completed_at: str | None = None
    thumbnail_url: str | None = None
    media_url: str | None = None
    download_url: str | None = None
    txt_url: str | None = None
    srt_url: str | None = None
    folder_id: str | None = None


class TranscriptionDetail(TranscriptionSummary):
    transcript_text: str | None = None
    segments: list[SegmentOut] = Field(default_factory=list)
    vocabulary: list[str] = Field(default_factory=list)
    vocabulary_ignored: list[str] = Field(default_factory=list)
    # Copy in the Open WebUI base of the folder: None when there is none to make.
    knowledge: dict[str, Any] | None = None
    skul: dict[str, Any] | None = None


class TranscriptionListOut(BaseModel):
    items: list[TranscriptionSummary]
    total: int
    limit: int
    offset: int
    local_only: bool = True


class YouTubeRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    title: str | None = Field(default=None, max_length=500)
    vocabulary: list[str] = Field(default_factory=list, max_length=1_000)
    folder_id: str | None = Field(default=None, max_length=36)

    @field_validator("url")
    @classmethod
    def strip_url(cls, value: str) -> str:
        return value.strip()


class VocabularyIn(BaseModel):
    terms: list[str] = Field(max_length=1_000)


class VocabularyOut(BaseModel):
    terms: list[str]
    max_terms: int
    max_term_length: int


class DeleteResponse(BaseModel):
    id: str
    deleted: bool


class ApiErrorBody(BaseModel):
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class ApiErrorResponse(BaseModel):
    error: ApiErrorBody


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def decode_stage_events(raw: list[dict[str, Any]] | None) -> list[StageEvent]:
    events: list[StageEvent] = []
    for item in raw or []:
        try:
            events.append(StageEvent.model_validate(item))
        except Exception:
            continue
    return events


def make_urls(record: Transcription) -> dict[str, str | None]:
    base = f"/api/transcriptions/{record.id}"
    completed = record.status == "completed"
    return {
        "thumbnail_url": f"{base}/thumbnail" if record.thumbnail_path else None,
        "media_url": f"{base}/media" if completed else None,
        "download_url": f"{base}/download" if completed else None,
        "txt_url": f"{base}/export/txt" if completed else None,
        "srt_url": f"{base}/export/srt" if completed else None,
    }


def to_summary(record: Transcription) -> TranscriptionSummary:
    return TranscriptionSummary(
        id=record.id,
        title=record.title,
        original_filename=record.original_filename,
        source=record.source,  # type: ignore[arg-type]
        source_url=record.source_url,
        status=record.status,  # type: ignore[arg-type]
        stage=record.stage,
        progress=record.progress,
        error_message=record.error_message,
        stage_events=decode_stage_events(record.stage_events),
        duration_seconds=record.duration_seconds,
        width=record.width,
        height=record.height,
        file_size=record.file_size,
        has_video=record.has_video,
        has_audio=record.has_audio,
        language_code=record.language_code,
        language_probability=record.language_probability,
        engine=record.engine,
        model=record.model,
        segment_count=record.segment_count,
        created_at=iso_utc(record.created_at) or "",
        updated_at=iso_utc(record.updated_at) or "",
        completed_at=iso_utc(record.completed_at),
        folder_id=record.folder_id,
        **make_urls(record),
    )


def segment_to_out(segment: Segment) -> SegmentOut:
    return SegmentOut(
        index=segment.index,
        start=segment.start_seconds,
        end=segment.end_seconds,
        text=segment.text,
        words=segment.words,
    )


def to_detail(record: Transcription) -> TranscriptionDetail:
    summary = to_summary(record)
    requested = record.vocabulary.requested if record.vocabulary else []
    used = record.vocabulary.used if record.vocabulary else None
    return TranscriptionDetail(
        **summary.model_dump(),
        transcript_text=record.transcript_text,
        segments=[segment_to_out(segment) for segment in record.segments],
        vocabulary=requested if used is None else used,
        vocabulary_ignored=[] if used is None else [t for t in requested if t not in used],
    )


class HistoryStageOut(BaseModel):
    stage: str
    status: str
    started_at: str | None = None
    finished_at: str | None = None
    seconds: float | None = None
    message: str | None = None


class HistoryEntryOut(BaseModel):
    id: int
    kind: str
    number: int
    trigger: str | None = None
    status: str
    stage: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    started_at: str
    finished_at: str | None = None
    seconds: float | None = None
    stages: list[HistoryStageOut] = Field(default_factory=list)
    # {"video" | "playback" | "audio": "reused" | "made" | "source"}
    files: dict[str, str] = Field(default_factory=dict)
    engine: str | None = None
    model: str | None = None
    encoder: str | None = None
    reconstructed: bool = False


def _seconds(start: str | datetime | None, end: str | datetime | None) -> float | None:
    def parse(value: str | datetime | None) -> datetime | None:
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value

    begin, finish = parse(start), parse(end)
    return round((finish - begin).total_seconds(), 1) if begin and finish else None


def history_out(event: TranscriptionEvent) -> HistoryEntryOut:
    details = event.details or {}
    stages = []
    for item in details.get("stages", []):
        try:
            stage = HistoryStageOut.model_validate(item)
        except Exception:
            continue
        stage.seconds = _seconds(stage.started_at, stage.finished_at)
        stages.append(stage)
    return HistoryEntryOut(
        id=event.id,
        kind=event.kind,
        number=event.number,
        trigger=event.trigger,
        status=event.status,
        stage=event.stage,
        error_code=event.error_code,
        error_message=event.error_message,
        started_at=iso_utc(event.started_at) or "",
        finished_at=iso_utc(event.finished_at),
        seconds=_seconds(event.started_at, event.finished_at),
        stages=stages,
        files={k: v for k, v in (details.get("files") or {}).items() if isinstance(v, str)},
        engine=details.get("engine"),
        model=details.get("model"),
        encoder=details.get("encoder"),
        reconstructed=bool(details.get("reconstructed")),
    )


class ConfigOut(BaseModel):
    app_name: str
    app_tagline: str
    logo_url: str | None = None
    colors: dict[str, str]
    limits: dict[str, int]
    accepted_formats: list[str]
    engine: dict[str, Any]
    ai: AiPrivacy
    # False as soon as an AI feature would send text outside the private network.
    local_only: bool


def build_config(
    settings: Settings, engine_status: dict[str, Any], ai: AiPrivacy
) -> ConfigOut:
    return ConfigOut(
        app_name=settings.app_name,
        app_tagline=settings.app_tagline,
        logo_url=settings.brand_logo_url or None,
        colors={
            "primary": settings.brand_primary,
            "secondary": settings.brand_secondary,
            "soft": settings.brand_soft,
            "ink": settings.brand_ink,
        },
        limits={
            "max_file_size_mb": settings.max_file_size_mb,
            "max_file_size_bytes": settings.max_file_size_bytes,
            "max_duration_minutes": settings.max_duration_minutes,
            "max_youtube_height": settings.max_youtube_height,
        },
        accepted_formats=["MP4", "MKV", "WEBM", "MOV", "AVI"],
        engine=engine_status,
        ai=ai,
        local_only=ai.local_only,
    )
