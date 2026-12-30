"""AI settings: profiles and connection to the model server."""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..errors import AppError
from ..services.ai.client import ModelClient, ModelInfo
from ..services.ai.errors import AiError
from ..services.ai.network import Locality, Provider, host_of
from ..services.ai.settings import (
    DEFAULT_CONTEXT_TOKENS,
    MAX_CONTEXT_TOKENS,
    MIN_CONTEXT_TOKENS,
    ActivateIn,
    AiSettingsOut,
    AiSettingsStore,
    ConnectionTestIn,
    Mode,
    ModeIn,
    ProfileIn,
)

logger = logging.getLogger(__name__)


def require_json(request: Request) -> None:
    """Refuse bodies a foreign web page can send without a CORS preflight."""
    if request.method in {"POST", "PUT", "PATCH"}:
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise AppError(
                "La requête doit être envoyée en JSON.", status_code=415, code="unsupported_media"
            )


router = APIRouter(prefix="/api/ai", tags=["ai"], dependencies=[Depends(require_json)])


class ConnectionTestOut(BaseModel):
    message: str
    host: str
    locality: Locality
    models: list[str]
    warnings: list[str] = Field(default_factory=list)


class ModelOut(BaseModel):
    name: str
    max_context: int | None
    # None: the service does not say, the user has to.
    suggested_context: int | None


class ModelsOut(BaseModel):
    # False: the service has no model list, the name must be typed.
    listed: bool
    models: list[ModelOut]


def _store(request: Request) -> AiSettingsStore:
    return request.app.state.ai_settings


@router.get("/settings", response_model=AiSettingsOut)
def get_settings(request: Request) -> AiSettingsOut:
    return _store(request).public()


def _log(message: str, result: AiSettingsOut) -> AiSettingsOut:
    """Log a change with the active profile. Names are typed by the user: not logged."""
    active = next((item for item in result.profiles if item.id == result.active), None)
    details = (
        active.model_dump(include={"host", "provider", "model", "locality", "key_saved"})
        if active
        else {}
    )
    logger.info(message, extra={"profiles": len(result.profiles), **details})
    return result


@router.post("/profiles", response_model=AiSettingsOut, status_code=201)
async def create_profile(payload: ProfileIn, request: Request) -> AiSettingsOut:
    return _log("Paramétrage IA créé", await _store(request).save(payload))


@router.put("/profiles/{profile_id}", response_model=AiSettingsOut)
async def update_profile(profile_id: str, payload: ProfileIn, request: Request) -> AiSettingsOut:
    return _log("Paramétrage IA modifié", await _store(request).save(payload, profile_id))


@router.post("/profiles/{profile_id}/duplicate", response_model=AiSettingsOut, status_code=201)
async def duplicate_profile(profile_id: str, request: Request) -> AiSettingsOut:
    return _log("Paramétrage IA dupliqué", await _store(request).duplicate(profile_id))


@router.post("/profiles/{profile_id}/activate", response_model=AiSettingsOut)
async def activate_profile(
    profile_id: str, payload: ActivateIn, request: Request
) -> AiSettingsOut:
    result = await _store(request).activate(profile_id, payload.confirm_external)
    return _log("Paramétrage IA activé", result)


@router.delete("/profiles/{profile_id}", response_model=AiSettingsOut)
async def delete_profile(profile_id: str, request: Request) -> AiSettingsOut:
    return _log("Paramétrage IA supprimé", await _store(request).delete(profile_id))


@router.put("/modes/{mode}", response_model=AiSettingsOut)
async def assign_mode(mode: Mode, payload: ModeIn, request: Request) -> AiSettingsOut:
    result = await _store(request).assign(mode, payload)
    return _log("Paramétrage IA d'un mode changé", result)


def _suggested_context(provider: Provider, info: ModelInfo) -> int | None:
    """The size set on the server, else a careful one: the maximum would fill the GPU."""
    if provider != "ollama":
        return min(info.default_context, MAX_CONTEXT_TOKENS) if info.default_context else None
    wanted = max(info.default_context or DEFAULT_CONTEXT_TOKENS, MIN_CONTEXT_TOKENS)
    return min(wanted, info.max_context or MAX_CONTEXT_TOKENS, MAX_CONTEXT_TOKENS)


def _explain_refusal(error: AiError, has_key: bool) -> AiError:
    if error.code != "ai_unauthorized":
        return error
    message = (
        "Le serveur refuse cette clé API. Vérifiez-la ou remplacez-la."
        if has_key
        else "Ce serveur demande une clé API. Saisissez-la dans le champ « Clé API »."
    )
    return AiError(message, code="ai_unauthorized")


@router.post("/models", response_model=ModelsOut)
async def list_models(payload: ConnectionTestIn, request: Request) -> ModelsOut:
    """Models able to write, with their context size. Called while the form is filled in."""
    connection = await _store(request).typed_connection(payload)
    log = {"host": host_of(connection.base_url), "provider": connection.provider}
    try:
        found = await ModelClient(connection).catalogue()
    except AiError as exc:
        # 404, 405…: the service answers but has no such list.
        if connection.provider == "openai" and exc.code in {"ai_not_found", "ai_refused"}:
            return ModelsOut(listed=False, models=[])
        logger.info("Liste des modèles IA indisponible", extra={**log, "code": exc.code})
        raise _explain_refusal(exc, connection.api_key is not None) from None
    models = [
        ModelOut(
            name=name,
            max_context=info.max_context,
            suggested_context=_suggested_context(connection.provider, info),
        )
        for name, info in found.items()
        if info.writes
    ]
    logger.info("Liste des modèles IA lue", extra={**log, "models": len(models)})
    return ModelsOut(listed=connection.provider == "ollama" or bool(found), models=models)


@router.post("/test", response_model=ConnectionTestOut)
async def test_connection(payload: ConnectionTestIn, request: Request) -> ConnectionTestOut:
    """Check the server, the key and the model, without sending any transcription."""
    connection = await _store(request).typed_connection(payload)
    client = ModelClient(connection, silence_timeout=60, total_timeout=90)
    started = time.perf_counter()
    host = host_of(connection.base_url)
    try:
        result = await _run_test(client, host)
    except AiError as exc:
        logger.warning(
            "Test de connexion IA en échec",
            extra={"host": host, "provider": connection.provider, "code": exc.code},
        )
        raise _explain_refusal(exc, connection.api_key is not None) from None
    logger.info(
        "Test de connexion IA réussi",
        extra={
            "host": host,
            "provider": connection.provider,
            "models": len(result.models),
            "duration_seconds": round(time.perf_counter() - started, 2),
        },
    )
    return result


async def _run_test(client: ModelClient, host: str) -> ConnectionTestOut:
    connection = client.connection
    locality = await client.locality()
    warnings: list[str] = []
    models: list[str] = []
    try:
        models = await client.list_models()
    except AiError as exc:
        # Some compatible services have no model list: the model name is then typed.
        if not (connection.provider == "openai" and exc.code == "ai_not_found" and connection.model):
            raise
        warnings.append("Ce service ne fournit pas la liste de ses modèles.")
    result = ConnectionTestOut(
        message=f"Connexion réussie : {len(models)} modèle{'s' if len(models) > 1 else ''}.",
        host=host,
        locality=locality,
        models=models,
        warnings=warnings,
    )
    if connection.provider == "openai" and await client.looks_like_ollama():
        result.warnings.append(
            "Ce serveur est un Ollama. Choisissez le type « Ollama » : c'est le seul qui permet "
            "de fixer la taille de contexte, sans quoi la transcription peut être tronquée."
        )
    if not connection.model:
        return result

    known = connection.model in models or f"{connection.model}:latest" in models
    if connection.provider == "ollama":
        if not known:
            raise AiError(
                f"Le serveur répond, mais le modèle « {connection.model} » n'y est pas installé.",
                code="ai_model_missing",
            )
        info = await client.info()
        if not info.writes:
            raise AiError(
                f"« {connection.model} » ne sait pas rédiger de texte. Choisissez un autre modèle.",
                code="ai_model_unsuitable",
            )
        if info.max_context and connection.context_tokens > info.max_context:
            raise AiError(
                f"Ce modèle lit au plus {info.max_context} jetons. Réduisez la taille de contexte.",
                code="ai_context_too_large",
                status_code=422,
            )
    else:
        # A model list is often public: only a real call proves that the key works.
        await client.complete([{"role": "user", "content": "Réponds : ok"}], max_tokens=16)
    result.message = f"Connexion réussie : le modèle « {connection.model} » est disponible."
    return result
