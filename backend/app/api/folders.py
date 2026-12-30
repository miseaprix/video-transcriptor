"""Folders of transcriptions, the Open WebUI knowledge base and the Skul notes they feed."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..database import session_scope
from ..errors import AppError
from ..models import Folder, KnowledgeDocument, SkulNote, Transcription, TranscriptionFolder
from ..services.ai.errors import AiError
from ..services.ai.network import host_of
from ..services.ai.openwebui import OpenWebUI
from ..services.knowledge import Syncs, status_out
from ..services.skul import DOMAINS, MAX_TAGS, TAG_RE, SkulSettings, SkulSettingsIn
from .ai import require_json

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["folders"], dependencies=[Depends(require_json)])

MAX_NAME = 80


class NameIn(BaseModel):
    name: str = Field(max_length=200)


class LinkIn(BaseModel):
    # None unlinks: the copies leave the base.
    profile_id: str | None = Field(default=None, max_length=36)
    knowledge_id: str | None = Field(default=None, max_length=100)
    knowledge_name: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=255)


class FolderChoiceIn(BaseModel):
    folder_id: str | None = Field(default=None, max_length=36)


class SkulIn(BaseModel):
    enabled: bool = False
    domain: str | None = Field(default=None, max_length=40)
    tags: list[str] = Field(default_factory=list, max_length=50)
    # Path of an existing page of the vault, e.g. wiki/projects/x/Index.md.
    link: str | None = Field(default=None, max_length=300)


def _sync(request: Request) -> Syncs:
    return request.app.state.knowledge


def _clean_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or len(name) > MAX_NAME:
        raise AppError(
            f"Donnez au dossier un nom de 1 à {MAX_NAME} caractères.",
            status_code=422,
            code="invalid_name",
        )
    return name


def _get(db: Any, folder_id: str) -> Folder:
    folder = db.get(Folder, folder_id)
    if folder is None:
        raise AppError("Ce dossier est introuvable.", status_code=404, code="not_found")
    return folder


def _check_unique(db: Any, name: str, folder_id: str | None = None) -> None:
    for other in db.scalars(select(Folder)).all():
        if other.id != folder_id and other.name.casefold() == name.casefold():
            raise AppError(
                f"Un dossier s'appelle déjà « {name} ».", status_code=409, code="name_taken"
            )


def _folders(db: Any) -> list[dict[str, Any]]:
    counts = dict(
        db.execute(
            select(TranscriptionFolder.folder_id, func.count()).group_by(
                TranscriptionFolder.folder_id
            )
        ).all()
    )

    def states(model: Any) -> dict[str, dict[str, int]]:
        found: dict[str, dict[str, int]] = {}
        for folder_id, status, count in db.execute(
            select(TranscriptionFolder.folder_id, model.status, func.count())
            .join(model, model.transcription_id == TranscriptionFolder.transcription_id)
            .group_by(TranscriptionFolder.folder_id, model.status)
        ).all():
            found.setdefault(folder_id, {})[status] = count
        return found

    knowledge, skul = states(KnowledgeDocument), states(SkulNote)
    folders = db.scalars(select(Folder)).all()
    return [
        {
            "id": folder.id,
            "name": folder.name,
            "profile_id": folder.profile_id,
            "knowledge_id": folder.knowledge_id,
            "knowledge_name": folder.knowledge_name,
            "model": folder.model,
            "linked": folder.linked,
            "count": counts.get(folder.id, 0),
            "sync": {
                status: knowledge.get(folder.id, {}).get(status, 0)
                for status in ("sent", "pending", "failed")
            },
            "skul": {
                "enabled": folder.skul_enabled,
                "domain": folder.skul_domain,
                "tags": list(folder.skul_tags or []),
                "link": folder.skul_link,
            },
            "skul_sync": {
                status: skul.get(folder.id, {}).get(status, 0)
                for status in ("sent", "pending", "failed")
            },
        }
        for folder in sorted(folders, key=lambda item: item.name.casefold())
    ]


def _all(request: Request) -> list[dict[str, Any]]:
    with session_scope(request.app.state.session_factory) as db:
        return _folders(db)


@router.get("/folders")
def list_folders(request: Request) -> list[dict[str, Any]]:
    return _all(request)


@router.post("/folders", status_code=201)
def create_folder(payload: NameIn, request: Request) -> list[dict[str, Any]]:
    name = _clean_name(payload.name)
    with session_scope(request.app.state.session_factory) as db:
        _check_unique(db, name)
        db.add(Folder(id=str(uuid.uuid4()), name=name))
    logger.info("Dossier créé")
    return _all(request)


@router.patch("/folders/{folder_id}")
def rename_folder(folder_id: str, payload: NameIn, request: Request) -> list[dict[str, Any]]:
    name = _clean_name(payload.name)
    with session_scope(request.app.state.session_factory) as db:
        folder = _get(db, folder_id)
        _check_unique(db, name, folder_id)
        folder.name = name
    return _all(request)


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: str, request: Request) -> list[dict[str, Any]]:
    """Its transcriptions stay, without a folder; their copies leave its base."""
    members = _sync(request).members(folder_id)
    with session_scope(request.app.state.session_factory) as db:
        db.delete(_get(db, folder_id))
    _sync(request).touch(members, now=True)
    logger.info("Dossier supprimé", extra={"transcriptions": len(members)})
    return _all(request)


def _openwebui_profile(request: Request, profile_id: str) -> None:
    profile = next(
        (item for item in request.app.state.ai_settings.public().profiles if item.id == profile_id),
        None,
    )
    if profile is None:
        raise AppError("Ce paramétrage IA n'existe plus.", status_code=404, code="not_found")
    if profile.provider != "openai":
        raise AppError(
            "Choisissez un paramétrage de type « compatible OpenAI » qui mène à Open WebUI.",
            status_code=422,
            code="kb_wrong_provider",
        )


@router.put("/folders/{folder_id}/knowledge")
def link_folder(folder_id: str, payload: LinkIn, request: Request) -> list[dict[str, Any]]:
    profile_id = payload.profile_id or None
    knowledge_id = (payload.knowledge_id or "").strip() or None
    if (profile_id is None) != (knowledge_id is None):
        raise AppError(
            "Choisissez le paramétrage Open WebUI et la base de connaissances.",
            status_code=422,
            code="kb_incomplete",
        )
    if profile_id is not None:
        _openwebui_profile(request, profile_id)
    with session_scope(request.app.state.session_factory) as db:
        folder = _get(db, folder_id)
        moved = (folder.profile_id, folder.knowledge_id) != (profile_id, knowledge_id)
        folder.profile_id = profile_id
        folder.knowledge_id = knowledge_id
        name = " ".join((payload.knowledge_name or "").split())[:200]
        folder.knowledge_name = (name or knowledge_id) if knowledge_id else None
        folder.model = ((payload.model or "").strip() or None) if knowledge_id else None
    if moved:
        # The copies follow the folder: into the new base, out of the old one.
        _sync(request).openwebui.touch_folder(folder_id, now=True)
    logger.info("Base de connaissances d'un dossier changée", extra={"linked": bool(knowledge_id)})
    return _all(request)


@router.post("/folders/{folder_id}/send", status_code=202)
def send_folder(folder_id: str, request: Request) -> list[dict[str, Any]]:
    """Send again every transcription of the folder, those of before the link included."""
    with session_scope(request.app.state.session_factory) as db:
        folder = _get(db, folder_id)
        if not (folder.linked or folder.skul_enabled):
            raise AppError(
                "Reliez d'abord ce dossier à une base de connaissances ou à Skul.",
                status_code=409,
                code="kb_not_linked",
            )
    _sync(request).touch_folder(folder_id, now=True)
    return _all(request)


def _clean_tags(raw: list[str]) -> list[str]:
    tags = list(dict.fromkeys(tag.strip().lstrip("#") for tag in raw if tag.strip()))
    if len(tags) > MAX_TAGS or not all(TAG_RE.match(tag) for tag in tags):
        raise AppError(
            f"Jusqu'à {MAX_TAGS} étiquettes, faites de lettres, chiffres, - ou /, sans espace.",
            status_code=422,
            code="skul_invalid_tags",
        )
    return tags


def _clean_link(raw: str | None) -> str | None:
    link = (raw or "").strip()
    if not link:
        return None
    if not link.endswith(".md"):
        link += ".md"
    parts = link.split("/")
    if link.startswith("/") or "\\" in link or any(p in {"", ".", ".."} or p.startswith(".") for p in parts):
        raise AppError(
            "Indiquez le chemin de la page dans le coffre, par exemple "
            "wiki/projects/alpha/Index.md.",
            status_code=422,
            code="skul_invalid_link",
        )
    return link


@router.put("/folders/{folder_id}/skul")
def set_skul(folder_id: str, payload: SkulIn, request: Request) -> list[dict[str, Any]]:
    """The reports of the folder as notes of Skul; disabled, the notes are archived."""
    domain = payload.domain or "personal"
    if domain not in DOMAINS:
        raise AppError("Ce domaine n'existe pas dans Skul.", status_code=422, code="skul_invalid_domain")
    tags, link = _clean_tags(payload.tags), _clean_link(payload.link)
    with session_scope(request.app.state.session_factory) as db:
        folder = _get(db, folder_id)
        folder.skul_enabled = payload.enabled
        folder.skul_domain = domain
        folder.skul_tags = tags
        folder.skul_link = link
    _sync(request).skul.touch_folder(folder_id, now=True)
    logger.info("Réglage Skul d'un dossier changé", extra={"enabled": payload.enabled})
    return _all(request)


# ----------------------------------------------------------------------
# Skul: its token never comes back to the browser.
# ----------------------------------------------------------------------
def _skul(request: Request) -> SkulSettings:
    return request.app.state.skul_settings


@router.get("/skul")
def skul_settings(request: Request) -> dict[str, Any]:
    return _skul(request).public()


@router.put("/skul")
def save_skul_settings(payload: SkulSettingsIn, request: Request) -> dict[str, Any]:
    result = _skul(request).save(payload)
    logger.info("Réglages Skul enregistrés", extra={"has_token": result["has_token"]})
    # The notes waiting for a token or an address can go now.
    with session_scope(request.app.state.session_factory) as db:
        waiting = db.scalars(
            select(SkulNote.transcription_id).where(SkulNote.status.in_(("pending", "failed")))
        ).all()
    _sync(request).skul.touch(waiting, now=True)
    return result


@router.post("/skul/test")
async def test_skul(request: Request) -> dict[str, Any]:
    """Opens a session and reads the rules of the vault: nothing is written."""
    client = await asyncio.to_thread(_skul(request).client)
    try:
        rules = await client.call("vault_rules", {})
    except AiError as exc:
        logger.info("Skul indisponible", extra={"host": host_of(client.url), "code": exc.code})
        raise
    finally:
        await client.close()
    return {"ok": True, "rules": len(rules) if isinstance(rules, list) else 0}


# ----------------------------------------------------------------------
# Open WebUI, through a saved AI profile: its key never comes back to the browser.
# ----------------------------------------------------------------------
def _client(request: Request, profile_id: str) -> OpenWebUI:
    _openwebui_profile(request, profile_id)
    return OpenWebUI(request.app.state.ai_settings.profile_connection(profile_id))


@router.get("/openwebui/{profile_id}")
async def openwebui_choices(profile_id: str, request: Request) -> dict[str, Any]:
    """The bases this key may write into, and the models of this Open WebUI."""
    client = _client(request, profile_id)
    try:
        bases = await client.bases()
        models = await client.models()
    except AiError as exc:
        logger.info(
            "Open WebUI indisponible", extra={"host": host_of(client.root), "code": exc.code}
        )
        raise
    return {"bases": [item for item in bases if item["writable"]], "models": models}


@router.post("/openwebui/{profile_id}/bases", status_code=201)
async def create_base(profile_id: str, payload: NameIn, request: Request) -> dict[str, Any]:
    name = " ".join(payload.name.split())
    if not name:
        raise AppError("Donnez un nom à la base.", status_code=422, code="invalid_name")
    base = await _client(request, profile_id).create_base(name)
    logger.info("Base de connaissances créée dans Open WebUI")
    return base


# ----------------------------------------------------------------------
# One transcription
# ----------------------------------------------------------------------
def _knowledge(request: Request, transcription_id: str) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        record = db.get(Transcription, transcription_id)
        if record is None:
            raise AppError("Cette transcription est introuvable.", status_code=404, code="not_found")
        return {
            "folder_id": record.folder_id,
            "knowledge": status_out(db.get(KnowledgeDocument, transcription_id)),
            "skul": status_out(db.get(SkulNote, transcription_id)),
        }


@router.put("/transcriptions/{transcription_id}/folder")
def move_transcription(
    transcription_id: str, payload: FolderChoiceIn, request: Request
) -> dict[str, Any]:
    with session_scope(request.app.state.session_factory) as db:
        record = db.get(Transcription, transcription_id)
        if record is None:
            raise AppError("Cette transcription est introuvable.", status_code=404, code="not_found")
        if payload.folder_id:
            _get(db, payload.folder_id)
        if record.folder_id != payload.folder_id:
            record.folder_link = (
                TranscriptionFolder(folder_id=payload.folder_id) if payload.folder_id else None
            )
    _sync(request).touch([transcription_id], now=True)
    return _knowledge(request, transcription_id)


@router.get("/transcriptions/{transcription_id}/knowledge")
def knowledge_state(transcription_id: str, request: Request) -> dict[str, Any]:
    return _knowledge(request, transcription_id)


@router.post("/transcriptions/{transcription_id}/knowledge/send", status_code=202)
def send_again(transcription_id: str, request: Request) -> dict[str, Any]:
    _knowledge(request, transcription_id)
    _sync(request).touch([transcription_id], now=True)
    return _knowledge(request, transcription_id)
