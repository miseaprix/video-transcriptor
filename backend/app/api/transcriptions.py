"""HTTP API for imports, library browsing, media delivery and exports."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ..config import Settings
from ..database import session_scope
from ..errors import AppError
from ..models import (
    Folder,
    KnowledgeDocument,
    SkulNote,
    Transcription,
    TranscriptionFolder,
    TranscriptionEvent,
    TranscriptionVocabulary,
    TranscriptionVoices,
)
from ..schemas import (
    DeleteResponse,
    HistoryEntryOut,
    TranscriptionDetail,
    TranscriptionListOut,
    TranscriptionSummary,
    YouTubeRequest,
    history_out,
    to_detail,
    to_summary,
)
from ..services.ai.jobs import ai_topic
from ..services.engines import SegmentResult
from ..services.knowledge import status_out
from ..services.media import (
    ACCEPTED_EXTENSIONS,
    PEAKS_PER_SECOND,
    build_srt,
    compute_peaks,
    remove_path,
    validate_extension,
)
from ..services.voices import labelled_turns, segment_words, speaker_text
from ..services.vocabulary import terms_for_import
from ..services.youtube import extract_youtube_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/transcriptions", tags=["transcriptions"])

MAX_MULTIPART_OVERHEAD = 8 * 1024 * 1024


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _filename(raw: str | None, fallback: str) -> str:
    name = Path(raw or "").name.strip()
    return name[:500] or fallback


def _title_from_filename(filename: str) -> str:
    stem = Path(filename).stem.strip().strip(".")
    if not stem:
        stem = "Vidéo importée"
    return " ".join(stem.split())[:500]


def _check_folder(request: Request, folder_id: str | None) -> TranscriptionFolder | None:
    """The link to the chosen folder, which must exist; nothing without a folder."""
    if not folder_id:
        return None
    with session_scope(request.app.state.session_factory) as db:
        if db.get(Folder, folder_id) is None:
            raise AppError("Ce dossier n'existe plus.", status_code=422, code="folder_not_found")
    return TranscriptionFolder(folder_id=folder_id)


def _duplicate_error(existing: Transcription) -> AppError:
    return AppError(
        "Cette vidéo a déjà été importée. Ouvrez la transcription existante pour éviter "
        "un traitement inutile.",
        status_code=409,
        code="duplicate",
        extra={
            "existing_id": existing.id,
            "existing_title": existing.title,
            "existing_status": existing.status,
        },
    )


def _safe_download_stem(title: str) -> str:
    cleaned = "".join(
        "_" if char in '<>:"/\\|?*\x00' or ord(char) < 32 else char for char in title
    ).strip(" .")
    return (cleaned or "transcription")[:120]


def _inside_media(settings: Settings, stored: str | None) -> Path:
    if not stored:
        raise AppError("Ce fichier n'est pas disponible.", status_code=404, code="not_found")
    assert settings.media_dir is not None
    path = Path(stored).resolve()
    root = settings.media_dir.resolve()
    if path != root and root not in path.parents:
        raise AppError("Chemin de fichier invalide.", status_code=404, code="not_found")
    if not path.is_file():
        raise AppError("Ce fichier n'est pas disponible.", status_code=404, code="not_found")
    return path


@router.post("/upload", response_model=TranscriptionSummary, status_code=202)
async def upload_video(
    request: Request,
    file: Annotated[UploadFile, File(description="Fichier vidéo à transcrire")],
    vocabulary: Annotated[
        str, Form(description="Termes propres à cet import, séparés par virgules ou lignes")
    ] = "",
    folder_id: Annotated[str, Form(max_length=36, description="Dossier de rangement")] = "",
) -> TranscriptionSummary:
    settings = _settings(request)
    assert settings.media_dir is not None
    original_filename = _filename(file.filename, "video.mp4")
    try:
        suffix = validate_extension(original_filename)
        terms = terms_for_import(request.app.state.session_factory, [vocabulary])
        folder = _check_folder(request, folder_id)
    except AppError:
        await file.close()
        raise

    tmp_dir = settings.media_dir / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = tmp_dir / f"{uuid.uuid4().hex}.upload"
    digest = hashlib.sha256()
    size = 0
    try:
        try:
            with temp_path.open("wb") as target:
                while chunk := await file.read(settings.upload_chunk_size):
                    size += len(chunk)
                    if size > settings.max_file_size_bytes:
                        raise AppError(
                            f"Le fichier dépasse la limite de {settings.max_file_size_mb} Mo.",
                            status_code=413,
                            code="file_too_large",
                        )
                    digest.update(chunk)
                    target.write(chunk)
        except OSError as exc:
            raise AppError(
                "Impossible d'enregistrer le fichier sur le disque du serveur.",
                status_code=500,
                code="storage_error",
            ) from exc
        finally:
            await file.close()

        if size <= 0:
            raise AppError("Le fichier envoyé est vide.", status_code=422, code="empty_file")
        file_hash = digest.hexdigest()

        with session_scope(request.app.state.session_factory) as db:
            existing = db.scalar(select(Transcription).where(Transcription.file_hash == file_hash))
            if existing is not None:
                raise _duplicate_error(existing)

        transcription_id = str(uuid.uuid4())
        work_dir = settings.media_dir / "transcriptions" / transcription_id
        work_dir.mkdir(parents=True, exist_ok=False)
        source_path = work_dir / f"source{suffix}"
        os.replace(temp_path, source_path)

        title = _title_from_filename(original_filename)
        with session_scope(request.app.state.session_factory) as db:
            record = Transcription(
                id=transcription_id,
                title=title,
                original_filename=original_filename,
                source="upload",
                source_key=f"upload:{file_hash}",
                file_hash=file_hash,
                status="queued",
                stage="receiving",
                progress=8,
                file_size=size,
                source_path=str(source_path),
                stage_events=[
                    {
                        "stage": "receiving",
                        "status": "done",
                        "at": _now(),
                        "message": f"Fichier reçu ({size / 1024 / 1024:.1f} Mo)",
                    }
                ],
            )
            if terms:
                record.vocabulary = TranscriptionVocabulary(requested=terms)
            record.folder_link = folder
            db.add(record)
            db.flush()
            summary = to_summary(record)

        request.app.state.runner.submit(transcription_id)
        logger.info(
            "Upload accepté",
            extra={
                "id": transcription_id,
                "request_id": request.state.request_id,
                "size": size,
                "file_name": original_filename,
            },
        )
        return summary
    except IntegrityError as exc:
        # Unique constraints protect against two simultaneous identical imports.
        work_dir = settings.media_dir / "transcriptions" / locals().get("transcription_id", "")
        if work_dir.is_dir():
            shutil.rmtree(work_dir, ignore_errors=True)
        with session_scope(request.app.state.session_factory) as db:
            existing = db.scalar(select(Transcription).where(Transcription.file_hash == locals().get("file_hash")))
        if existing is not None:
            raise _duplicate_error(existing) from exc
        raise AppError(
            "Le fichier n'a pas pu être enregistré dans la bibliothèque.",
            status_code=500,
            code="database_error",
        ) from exc
    except AppError:
        raise
    except Exception as exc:
        logger.exception("Échec de l'upload")
        raise AppError(
            "L'import de la vidéo a échoué. Réessayez.",
            status_code=500,
            code="upload_failed",
        ) from exc
    finally:
        temp_path.unlink(missing_ok=True)


@router.post("/youtube", response_model=TranscriptionSummary, status_code=202)
def import_youtube(payload: YouTubeRequest, request: Request) -> TranscriptionSummary:
    video_id, canonical_url = extract_youtube_id(payload.url)
    source_key = f"youtube:{video_id}"
    terms = terms_for_import(request.app.state.session_factory, payload.vocabulary)
    folder = _check_folder(request, payload.folder_id)

    with session_scope(request.app.state.session_factory) as db:
        existing = db.scalar(select(Transcription).where(Transcription.source_key == source_key))
        if existing is not None:
            raise _duplicate_error(existing)

        transcription_id = str(uuid.uuid4())
        title = (payload.title or "").strip() or "Vidéo YouTube"
        record = Transcription(
            id=transcription_id,
            title=title[:500],
            source="youtube",
            source_url=canonical_url,
            source_key=source_key,
            status="queued",
            stage="receiving",
            progress=8,
            stage_events=[
                {
                    "stage": "receiving",
                    "status": "running",
                    "at": _now(),
                    "message": "En attente du téléchargement YouTube",
                }
            ],
        )
        if terms:
            record.vocabulary = TranscriptionVocabulary(requested=terms)
        record.folder_link = folder
        db.add(record)
        db.flush()
        summary = to_summary(record)

    request.app.state.runner.submit(transcription_id)
    logger.info(
        "Import YouTube accepté",
        extra={
            "id": transcription_id,
            "request_id": request.state.request_id,
            "video_id": video_id,
        },
    )
    return summary


@router.get("", response_model=TranscriptionListOut)
def list_transcriptions(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    sort: Literal["recent", "oldest"] = Query(default="recent"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    folder: str | None = Query(default=None, max_length=36, description="Dossier, ou « none »"),
) -> TranscriptionListOut:
    conditions = []
    if folder == "none":
        conditions.append(~Transcription.folder_link.has())
    elif folder:
        conditions.append(Transcription.folder_link.has(TranscriptionFolder.folder_id == folder))
    if q and q.strip():
        term = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{term}%"
        conditions.append(
            or_(
                Transcription.title.ilike(pattern, escape="\\"),
                Transcription.original_filename.ilike(pattern, escape="\\"),
                Transcription.transcript_text.ilike(pattern, escape="\\"),
            )
        )

    order = (
        Transcription.created_at.asc() if sort == "oldest" else Transcription.created_at.desc()
    )
    with session_scope(request.app.state.session_factory) as db:
        total = db.scalar(select(func.count(Transcription.id)).where(*conditions)) or 0
        items = list(
            db.scalars(
                select(Transcription)
                .where(*conditions)
                .order_by(order)
                .limit(limit)
                .offset(offset)
            ).all()
        )
        summaries = [to_summary(item) for item in items]
    return TranscriptionListOut(
        items=summaries,
        total=total,
        limit=limit,
        offset=offset,
        local_only=True,
    )


def _get_record(db: Any, transcription_id: str, *, with_segments: bool = False) -> Transcription:
    statement = select(Transcription).where(Transcription.id == transcription_id)
    if with_segments:
        statement = statement.options(selectinload(Transcription.segments))
    record = db.scalar(statement)
    if record is None:
        raise AppError(
            "Cette transcription est introuvable.",
            status_code=404,
            code="not_found",
        )
    return record


@router.get("/{transcription_id}", response_model=TranscriptionDetail)
def get_transcription(transcription_id: str, request: Request) -> TranscriptionDetail:
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id, with_segments=True)
        detail = to_detail(record)
        detail.knowledge = status_out(db.get(KnowledgeDocument, transcription_id))
        detail.skul = status_out(db.get(SkulNote, transcription_id))
        return detail


@router.get("/{transcription_id}/status", response_model=TranscriptionSummary)
def get_status(transcription_id: str, request: Request) -> TranscriptionSummary:
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id)
        return to_summary(record)


@router.get("/{transcription_id}/history", response_model=list[HistoryEntryOut])
def get_history(transcription_id: str, request: Request) -> list[HistoryEntryOut]:
    """Processing attempts and generated reports, the most recent first."""
    with session_scope(request.app.state.session_factory) as db:
        _get_record(db, transcription_id)
        events = db.scalars(
            select(TranscriptionEvent)
            .where(TranscriptionEvent.transcription_id == transcription_id)
            .order_by(TranscriptionEvent.started_at.desc(), TranscriptionEvent.id.desc())
        )
        return [history_out(event) for event in events]


@router.delete("/{transcription_id}", response_model=DeleteResponse)
def delete_transcription(transcription_id: str, request: Request) -> DeleteResponse:
    settings = _settings(request)
    request.app.state.runner.cancel(transcription_id)
    request.app.state.ai_runner.cancel_all(transcription_id)
    request.app.state.voice_runner.cancel(transcription_id)
    directory = None
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id)
        if settings.media_dir:
            directory = settings.media_dir / "transcriptions" / record.id
        db.delete(record)
    if directory is not None:
        remove_path(directory)
    # Its copy leaves the base of its folder.
    request.app.state.knowledge.touch([transcription_id], now=True)
    for topic in (transcription_id, ai_topic(transcription_id)):
        request.app.state.broker.publish(topic, {"type": "deleted", "id": transcription_id})
    logger.info("Transcription supprimée", extra={"id": transcription_id})
    return DeleteResponse(id=transcription_id, deleted=True)


@router.post("/{transcription_id}/retry", response_model=TranscriptionSummary, status_code=202)
def retry_transcription(transcription_id: str, request: Request) -> TranscriptionSummary:
    """Queue a failed transcription again; the pipeline reuses the files already whole."""
    if request.app.state.runner.is_running(transcription_id):
        raise AppError(
            "Un traitement est déjà en cours sur cette transcription.",
            status_code=409,
            code="job_running",
        )
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id)
        if record.status != "failed":
            raise AppError(
                "Seule une transcription en échec peut être relancée.",
                status_code=409,
                code="not_failed",
            )
        source = Path(record.source_path) if record.source_path else None
        if record.source != "youtube" and not (source and source.is_file()):
            raise AppError(
                "Le fichier source est introuvable. Importez à nouveau la vidéo.",
                status_code=409,
                code="source_missing",
            )
        events = list(record.stage_events or []) + [
            {"stage": "queued", "status": "info", "at": _now(), "message": "Relance demandée."}
        ]
        # Conditional: of two simultaneous relaunches, only one is accepted.
        claimed = db.execute(
            update(Transcription)
            .where(Transcription.id == transcription_id, Transcription.status == "failed")
            .values(
                status="queued",
                stage="queued",
                progress=0,
                error_message=None,
                stage_events=events,
                updated_at=datetime.now(timezone.utc),
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        if not claimed:
            raise AppError(
                "Seule une transcription en échec peut être relancée.",
                status_code=409,
                code="not_failed",
            )
        db.refresh(record)
        summary = to_summary(record)

    request.app.state.broker.publish(
        transcription_id, {"type": "progress", "transcription": summary.model_dump()}
    )
    request.app.state.runner.submit(transcription_id, "retry")
    logger.info(
        "Transcription relancée",
        extra={"id": transcription_id, "request_id": request.state.request_id},
    )
    return summary


@router.get("/{transcription_id}/thumbnail")
def get_thumbnail(transcription_id: str, request: Request) -> FileResponse:
    settings = _settings(request)
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id)
        path = _inside_media(settings, record.thumbnail_path)
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/{transcription_id}/media")
def stream_media(transcription_id: str, request: Request) -> FileResponse:
    settings = _settings(request)
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id)
        path = _inside_media(settings, record.playback_path)
    media_type = "video/mp4"
    if path.suffix.lower() == ".m4a":
        media_type = "audio/mp4"
    elif path.suffix.lower() == ".webm":
        media_type = "video/webm"
    return FileResponse(
        path,
        media_type=media_type,
        content_disposition_type="inline",
    )


@router.get("/{transcription_id}/peaks")
def get_peaks(transcription_id: str, request: Request) -> Response:
    """Waveform of the playable file: one byte per peak, computed once then kept beside it."""
    settings = _settings(request)
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id)
        media = _inside_media(settings, record.playback_path)
    cached = media.parent / "peaks.u8"
    # A relaunch may prepare the file again: its waveform then follows.
    if not cached.is_file() or cached.stat().st_mtime < media.stat().st_mtime:
        compute_peaks(media, cached)
    return Response(
        content=cached.read_bytes(),
        media_type="application/octet-stream",
        headers={
            "X-Peaks-Per-Second": str(PEAKS_PER_SECOND),
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.get("/{transcription_id}/download")
def download_media(transcription_id: str, request: Request) -> FileResponse:
    settings = _settings(request)
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id)
        path = _inside_media(settings, record.playback_path)
        title = record.title
    extension = path.suffix or ".mp4"
    return FileResponse(
        path,
        media_type="video/mp4" if extension == ".mp4" else "application/octet-stream",
        filename=f"{_safe_download_stem(title)}{extension}",
        content_disposition_type="attachment",
    )


def _turns(db: Any, record: Transcription) -> dict[int, list[tuple[str, str]]]:
    row = db.get(TranscriptionVoices, record.id)
    return labelled_turns(row, segment_words(record.segments)) if row else {}


@router.get("/{transcription_id}/export/txt")
def export_txt(transcription_id: str, request: Request) -> Response:
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id, with_segments=True)
        if not record.transcript_text:
            raise AppError(
                "La transcription n'est pas encore disponible.",
                status_code=404,
                code="transcript_not_ready",
            )
        # Names are added at each export: correcting one never leaves an old file behind.
        text = speaker_text(_turns(db, record)) or record.transcript_text
        title = record.title
    filename = f"{_safe_download_stem(title)}.txt"
    return Response(
        content=text,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        },
    )


@router.get("/{transcription_id}/export/srt")
def export_srt(transcription_id: str, request: Request) -> Response:
    with session_scope(request.app.state.session_factory) as db:
        record = _get_record(db, transcription_id, with_segments=True)
        turns = _turns(db, record)
        if not turns and record.srt_path and Path(record.srt_path).is_file():
            content = Path(record.srt_path).read_text(encoding="utf-8")
        elif record.segments:
            content = build_srt(
                [
                    SegmentResult(
                        start=segment.start_seconds,
                        end=segment.end_seconds,
                        text=segment.text,
                    )
                    for segment in record.segments
                ],
                turns,
            )
        else:
            raise AppError(
                "Les sous-titres ne sont pas encore disponibles.",
                status_code=404,
                code="transcript_not_ready",
            )
        title = record.title
    filename = f"{_safe_download_stem(title)}.srt"
    return Response(
        content=content,
        media_type="application/x-subrip; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        },
    )


__all__ = ["router", "MAX_MULTIPART_OVERHEAD", "ACCEPTED_EXTENSIONS"]
