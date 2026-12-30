"""FastAPI application factory and application lifecycle."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__
from .api import ai, ai_content, folders, system, transcriptions, voices, ws
from .config import Settings, get_settings
from .database import build_session_factory, create_db_engine
from .errors import AppError
from .logging_config import configure_logging
from .services.ai.jobs import AiRunner
from .services.ai.secrets import SecretStore
from .services.ai.settings import AiSettingsStore
from .services.cleanup import cleanup_loop, cleanup_storage
from .services.engines import EngineManager
from .services import history
from .services.events import EventBroker
from .services.knowledge import KnowledgeSync, Syncs
from .services.media import video_encoder
from .services.skul import SkulSettings, SkulSync
from .services.pipeline import Pipeline
from .services.runner import JobRunner
from .services.voice_jobs import VoiceRunner

logger = logging.getLogger(__name__)

MAX_MULTIPART_OVERHEAD = 8 * 1024 * 1024
IMPORT_PATHS = {"/api/transcriptions/upload", "/api/transcriptions/youtube"}
REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


def _log_refused_import(scope: Scope, *, code: str, status: int, **extra: Any) -> None:
    """Trace a refused import, without the submitted URL, file name or body."""
    if scope.get("method") != "POST" or scope["path"].rstrip("/") not in IMPORT_PATHS:
        return
    logger.warning(
        "Import refusé",
        extra={
            "request_id": scope.get("state", {}).get("request_id"),
            "path": scope["path"],
            "code": code,
            "status": status,
            **extra,
        },
    )


def _should_log_request(path: str, method: str, status: int) -> bool:
    if path.startswith("/assets/"):
        return False
    # Successful reads of a transcription are polling and media ranges: pure noise.
    is_read = method in {"GET", "HEAD", "OPTIONS"}
    return not (path.startswith("/api/transcriptions/") and is_read and status < 400)


class UploadSizeLimitMiddleware:
    """Reject oversized uploads before Starlette parses the multipart body."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] == "POST"
            and scope["path"].rstrip("/") == "/api/transcriptions/upload"
        ):
            headers = {key.lower(): value for key, value in scope.get("headers", [])}
            raw_length = headers.get(b"content-length")
            if raw_length:
                try:
                    length = int(raw_length)
                except ValueError:
                    length = 0
                if length > self.max_bytes + MAX_MULTIPART_OVERHEAD:
                    _log_refused_import(scope, code="file_too_large", status=413)
                    body = json.dumps(
                        {
                            "error": {
                                "code": "file_too_large",
                                "message": (
                                    "Le fichier dépasse la taille maximale autorisée "
                                    f"({self.max_bytes // (1024 * 1024)} Mo)."
                                ),
                                "retryable": False,
                                "details": {},
                            }
                        },
                        ensure_ascii=False,
                    ).encode("utf-8")
                    await send(
                        {
                            "type": "http.response.start",
                            "status": 413,
                            "headers": [
                                (b"content-type", b"application/json; charset=utf-8"),
                                (b"content-length", str(len(body)).encode()),
                            ],
                        }
                    )
                    await send({"type": "http.response.body", "body": body})
                    return
        await self.app(scope, receive, send)


def _find_frontend_dist(settings: Settings) -> Path | None:
    if settings.frontend_dist:
        return settings.frontend_dist if (settings.frontend_dist / "index.html").is_file() else None
    candidates = [
        Path.cwd() / "frontend" / "dist",
        Path(__file__).resolve().parents[2] / "frontend" / "dist",
        Path("/app/frontend/dist"),
    ]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.ensure_directories()
    configure_logging(
        settings.log_level,
        settings.log_json,
        log_file=settings.log_file,
        max_bytes=settings.log_file_max_mb * 1024 * 1024,
        backup_count=settings.log_file_backups,
    )

    if settings.hf_home:
        os.environ.setdefault("HF_HOME", str(settings.hf_home))
        os.environ.setdefault("HF_HUB_CACHE", str(settings.hf_home / "hub"))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.started_at = time.time()
        app.state.version = __version__
        app.state.settings = settings

        db_engine = create_db_engine(settings)
        session_factory = build_session_factory(db_engine)
        app.state.db_engine = db_engine
        app.state.session_factory = session_factory

        secrets = SecretStore(settings.data_dir)
        app.state.ai_settings = AiSettingsStore(session_factory, secrets)
        app.state.skul_settings = SkulSettings(session_factory, secrets)
        app.state.ai_settings.migrate()

        engine_manager = EngineManager(settings)
        app.state.engine = engine_manager

        broker = EventBroker()
        app.state.broker = broker

        pipeline = Pipeline(settings, session_factory, engine_manager, broker)
        runner = JobRunner(settings, session_factory, pipeline, broker)
        app.state.pipeline = pipeline
        app.state.runner = runner

        try:
            await asyncio.to_thread(cleanup_storage, settings, session_factory)
        except Exception:
            logger.exception("Nettoyage initial impossible")

        try:  # avant la reprise : les tentatives interrompues y sont reconstituées
            await asyncio.to_thread(history.backfill, session_factory)
        except Exception:
            logger.exception("Reconstitution de l'historique impossible")

        # Avant la reprise des jobs : l'essai d'encodage ne croise pas une conversion.
        await asyncio.to_thread(video_encoder)
        runner.recover_pending()

        ai_runner = AiRunner(settings, session_factory, app.state.ai_settings, broker)
        app.state.ai_runner = ai_runner
        ai_runner.recover()

        knowledge = Syncs(
            KnowledgeSync(settings, session_factory, app.state.ai_settings),
            SkulSync(settings, session_factory, app.state.skul_settings),
        )
        app.state.knowledge = knowledge
        ai_runner.knowledge = knowledge
        pipeline.on_completed = lambda transcription_id: knowledge.touch([transcription_id])
        knowledge.start()

        voice_runner = VoiceRunner(settings, session_factory)
        app.state.voice_runner = voice_runner
        voice_runner.recover()

        cleanup_task = asyncio.create_task(cleanup_loop(settings, session_factory))
        logger.info(
            "Application démarrée",
            extra={
                "app": settings.app_name,
                "version": __version__,
                "engine": engine_manager.status().get("engine"),
            },
        )
        try:
            yield
        finally:
            cleanup_task.cancel()
            try:
                await cleanup_task
            except asyncio.CancelledError:
                pass
            await knowledge.shutdown()
            await ai_runner.shutdown()
            await asyncio.to_thread(voice_runner.shutdown)
            runner.shutdown()
            db_engine.dispose()
            logger.info("Application arrêtée")

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="Transcription vidéo locale, sans API cloud.",
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(UploadSizeLimitMiddleware, max_bytes=settings.max_file_size_bytes)

    @app.middleware("http")
    async def request_logging(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("x-request-id") or ""
        if not REQUEST_ID_RE.fullmatch(request_id):
            request_id = uuid.uuid4().hex[:12]
        request.state.request_id = request_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "Requête en erreur",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                },
            )
            raise
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        response.headers["X-Request-ID"] = request_id
        if _should_log_request(request.url.path, request.method, response.status_code):
            logger.info(
                "Requête HTTP",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": elapsed_ms,
                },
            )
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= 500:
            logger.error(
                "Erreur applicative",
                extra={
                    "request_id": getattr(request.state, "request_id", None),
                    "code": exc.code,
                    "status": exc.status_code,
                    "error_message": exc.message,
                },
            )
        else:
            existing_id = exc.extra.get("existing_id")
            _log_refused_import(
                request.scope,
                code=exc.code,
                status=exc.status_code,
                **({"existing_id": existing_id} if existing_id else {}),
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "retryable": exc.retryable,
                    "details": jsonable_encoder(exc.extra),
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Field names only: the rejected values may hold a private link.
        _log_refused_import(
            request.scope,
            code="validation_error",
            status=422,
            fields=[".".join(str(part) for part in error["loc"]) for error in exc.errors()],
        )
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Les données envoyées sont invalides.",
                    "retryable": False,
                    # Without the rejected input: it may hold an API key.
                    "details": {
                        "errors": [
                            {"type": error["type"], "loc": error["loc"], "msg": error["msg"]}
                            for error in exc.errors()
                        ]
                    },
                }
            },
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
        _log_refused_import(request.scope, code="http_error", status=exc.status_code)
        message = exc.detail if isinstance(exc.detail, str) else "La requête a échoué."
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": "http_error",
                    "message": message,
                    "retryable": exc.status_code >= 500,
                    "details": {},
                }
            },
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Erreur non gérée")
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "Une erreur interne est survenue. Consultez les logs du serveur.",
                    "retryable": True,
                    "details": {},
                }
            },
        )

    app.include_router(system.router)
    app.include_router(ai.router)
    app.include_router(ai_content.router)
    app.include_router(voices.router)
    app.include_router(folders.router)
    app.include_router(transcriptions.router)
    app.include_router(ws.router)

    frontend_dist = _find_frontend_dist(settings)
    if frontend_dist is not None:
        assets = frontend_dist / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> Any:
            if full_path.startswith(("api/", "ws/", "health")):
                raise HTTPException(status_code=404, detail="Ressource introuvable.")
            candidate = (frontend_dist / full_path).resolve()
            if (
                full_path
                and frontend_dist in candidate.parents
                and candidate.is_file()
                and candidate.name != "index.html"
            ):
                return FileResponse(candidate)
            return FileResponse(
                frontend_dist / "index.html",
                headers={"Cache-Control": "no-cache"},
            )

        logger.info("Frontend statique servi par FastAPI", extra={"path": str(frontend_dist)})
    else:

        @app.get("/", include_in_schema=False)
        async def root() -> dict[str, str]:
            return {
                "app": settings.app_name,
                "message": "API prête. Lancez le frontend Vite sur http://localhost:5173.",
                "docs": "/api/docs",
            }

    return app


app = create_app()
