"""Health checks and public runtime configuration."""

from __future__ import annotations

import shutil
import time
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import text

from ..database import session_scope
from ..schemas import ConfigOut, VocabularyIn, VocabularyOut, build_config
from ..services.vocabulary import (
    MAX_TERM_LENGTH,
    MAX_TERMS,
    load_default_terms,
    save_default_terms,
)

router = APIRouter(tags=["system"])


def _engine_status(request: Request) -> dict[str, Any]:
    return request.app.state.engine.status()


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    database_ok = False
    try:
        with request.app.state.session_factory() as db:
            db.execute(text("SELECT 1"))
        database_ok = True
    except Exception:
        database_ok = False
    settings = request.app.state.settings
    disk = shutil.disk_usage(settings.data_dir)
    return {
        "status": "ok" if database_ok else "degraded",
        "app": settings.app_name,
        "version": request.app.state.version,
        "database": "ok" if database_ok else "error",
        "storage": {
            "free_bytes": disk.free,
            "total_bytes": disk.total,
        },
        "uptime_seconds": round(time.time() - request.app.state.started_at, 1),
    }


@router.get("/health/whisper")
def whisper_health(request: Request) -> dict[str, Any]:
    status = _engine_status(request)
    return {"ok": bool(status.get("available")), **status}


@router.get("/api/config", response_model=ConfigOut)
def public_config(request: Request) -> ConfigOut:
    settings = request.app.state.settings
    return build_config(
        settings, _engine_status(request), request.app.state.ai_settings.privacy()
    )


def _vocabulary_out(terms: list[str]) -> VocabularyOut:
    return VocabularyOut(terms=terms, max_terms=MAX_TERMS, max_term_length=MAX_TERM_LENGTH)


@router.get("/api/vocabulary", response_model=VocabularyOut)
def get_vocabulary(request: Request) -> VocabularyOut:
    with session_scope(request.app.state.session_factory) as db:
        return _vocabulary_out(load_default_terms(db))


@router.put("/api/vocabulary", response_model=VocabularyOut)
def update_vocabulary(payload: VocabularyIn, request: Request) -> VocabularyOut:
    return _vocabulary_out(save_default_terms(request.app.state.session_factory, payload.terms))


@router.get("/api/system")
def system_info(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "app_name": settings.app_name,
        "version": request.app.state.version,
        "local_only": public_config(request).local_only,
        "limits": {
            "max_file_size_mb": settings.max_file_size_mb,
            "max_duration_minutes": settings.max_duration_minutes,
        },
        "engine": _engine_status(request),
    }
