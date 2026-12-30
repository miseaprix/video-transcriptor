"""AI profiles: storage, validation and what the browser may know about them.

A profile is a complete, named connection. One is active and serves every mode, except the
modes to which another profile was assigned. The key of a profile is kept by `SecretStore`
under the identifier of the profile.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import uuid
from typing import TYPE_CHECKING, Any, Literal, get_args

from pydantic import BaseModel, Field

from sqlalchemy import select

from ...database import session_scope
from ...models import AppSetting, Folder
from .client import Connection
from .errors import AiError
from .network import Locality, Provider, host_of, normalise_base_url, origin_of, resolve
from .secrets import SecretStore

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

AI_PROFILES_KEY = "ai_profiles"
# Format of the first version: one default connection and overrides per mode.
LEGACY_SETTINGS_KEY = "ai_settings"
LEGACY_DEFAULT_SLOT = "default"
DEFAULT_CONTEXT_TOKENS = 16_384
MIN_CONTEXT_TOKENS = 4_096
MAX_CONTEXT_TOKENS = 1_048_576
MAX_KEY_LENGTH = 4_096
MAX_NAME_LENGTH = 80

Mode = Literal["summary", "actions", "chat"]
MODES: tuple[Mode, ...] = get_args(Mode)
MODE_LABELS: dict[Mode, str] = {
    "summary": "Compte-rendu",
    "actions": "Actions & Décisions",
    "chat": "Chat IA",
}


class ConnectionIn(BaseModel):
    provider: Provider = "ollama"
    base_url: str = Field(max_length=2_048)
    model: str = Field(default="", max_length=255)
    context_tokens: int = Field(
        default=DEFAULT_CONTEXT_TOKENS, ge=MIN_CONTEXT_TOKENS, le=MAX_CONTEXT_TOKENS
    )
    # None keeps the saved key, as long as the origin has not changed.
    api_key: str | None = None
    clear_api_key: bool = False


class ConnectionTestIn(ConnectionIn):
    # Saved profile whose key may be used, if the origin is still the same.
    profile: str | None = Field(default=None, max_length=36)


class ProfileIn(ConnectionIn):
    name: str = Field(max_length=200)
    keep_alive_seconds: Literal[0, 60, 300] = 60
    confirm_external: bool = False


class ActivateIn(BaseModel):
    confirm_external: bool = False


class ModeSettings(BaseModel):
    # None follows the active profile.
    profile: str | None = Field(default=None, max_length=36)
    # Another model of the server of this profile; None keeps the model of the profile.
    model: str | None = Field(default=None, max_length=255)
    context_tokens: int | None = Field(
        default=None, ge=MIN_CONTEXT_TOKENS, le=MAX_CONTEXT_TOKENS
    )
    # The chosen model may complete its answers with what it finds elsewhere. Chat only.
    own_sources: bool = False


class ModeIn(ModeSettings):
    confirm_external: bool = False


class ProfileOut(BaseModel):
    id: str
    name: str
    provider: Provider
    base_url: str
    host: str
    model: str
    context_tokens: int
    keep_alive_seconds: int
    key_saved: bool
    locality: Locality


class AiSettingsOut(BaseModel):
    configured: bool
    active: str | None = None
    profiles: list[ProfileOut] = Field(default_factory=list)
    modes: dict[Mode, ModeSettings] = Field(default_factory=dict)
    # The address changed and the key, bound to the old one, was erased.
    key_dropped: bool = False
    # Modes whose own choice was made for the former server or model of the changed profile.
    modes_reset: list[Mode] = Field(default_factory=list)


class AiPrivacy(BaseModel):
    """Where the text of a transcription goes when an AI feature is used."""

    configured: bool
    # The least private of the connections in use.
    locality: Locality
    # Every host used by a mode, then those which are not known to be private.
    hosts: list[str] = Field(default_factory=list)
    outside_hosts: list[str] = Field(default_factory=list)
    # Host of the chat when its model has its own sources: it may send the text elsewhere.
    relay_host: str | None = None

    @property
    def local_only(self) -> bool:
        return self.locality in {"machine", "network"} and self.relay_host is None


def check_key(key: str | None) -> str | None:
    cleaned = (key or "").strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_KEY_LENGTH or not cleaned.isascii() or not cleaned.isprintable():
        raise AiError(
            "La clé API contient des caractères non valides.", code="ai_invalid_key", status_code=422
        )
    return cleaned


def _clean_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or len(name) > MAX_NAME_LENGTH:
        raise AiError(
            f"Donnez au paramétrage un nom de 1 à {MAX_NAME_LENGTH} caractères.",
            code="ai_invalid_name",
            status_code=422,
        )
    return name


def _mode_entry(value: Any) -> dict[str, Any]:
    """Settings of a mode. They were first saved as the identifier of a profile, or nothing."""
    return ModeSettings(**(value if isinstance(value, dict) else {"profile": value})).model_dump()


def _find(stored: dict[str, Any], profile_id: str) -> dict[str, Any]:
    for profile in stored["profiles"]:
        if profile["id"] == profile_id:
            return profile
    raise AiError("Ce paramétrage n'existe plus.", code="ai_profile_not_found", status_code=404)


def _reset_choices(
    stored: dict[str, Any], previous: dict[str, Any], changed: dict[str, Any]
) -> list[Mode]:
    """Forget what was chosen in a mode for a server or a model which is no longer there."""
    moved = any(previous[name] != changed[name] for name in ("provider", "base_url"))
    reset: list[Mode] = []
    for mode in MODES:
        choice = stored["modes"][mode]
        if choice["profile"] != previous["id"]:
            continue
        other_model = moved or (not choice["model"] and previous["model"] != changed["model"])
        if (moved and choice["model"]) or (other_model and choice["own_sources"]):
            stored["modes"][mode] = _mode_entry(previous["id"])
            reset.append(mode)
    return reset


async def _locality(base_url: str, confirmed: bool) -> Locality:
    """Where the service is now; leaving the private network needs a confirmation."""
    try:
        locality: Locality = (await resolve(base_url)).locality
    except AiError as exc:
        if exc.code != "ai_host_not_found":
            raise
        locality = "unknown"
    if locality in {"external", "unknown"} and not confirmed:
        host = host_of(base_url)
        reason = (
            f"« {host} » n'est ni sur cette machine ni sur votre réseau privé : le texte "
            "des transcriptions lui sera envoyé."
            if locality == "external"
            else f"Impossible de vérifier que « {host} » est sur votre réseau privé : le "
            "texte des transcriptions pourrait sortir de chez vous."
        )
        raise AiError(
            reason,
            code="ai_external_confirmation",
            status_code=409,
            extra={"host": host, "locality": locality},
        )
    return locality


class AiSettingsStore:
    def __init__(self, session_factory: sessionmaker[Session], secrets: SecretStore) -> None:
        self.session_factory = session_factory
        self.secrets = secrets
        self._lock = asyncio.Lock()

    def _load(self) -> dict[str, Any]:
        with session_scope(self.session_factory) as db:
            setting = db.get(AppSetting, AI_PROFILES_KEY)
            stored = (
                copy.deepcopy(setting.value)
                if setting
                else {"active": None, "profiles": [], "modes": {}}
            )
        stored["modes"] = {mode: _mode_entry(stored["modes"].get(mode)) for mode in MODES}
        return stored

    def _write(self, stored: dict[str, Any]) -> None:
        with session_scope(self.session_factory) as db:
            db.merge(AppSetting(key=AI_PROFILES_KEY, value=stored))

    # ------------------------------------------------------------------
    # Migration
    # ------------------------------------------------------------------
    def migrate(self) -> None:
        """Turn the settings of the first version into profiles, keys included.

        The old slots become the identifiers of the profiles, so their keys do not move. The
        copied keys are written before the database: an interruption is made good by running
        it again.
        """
        with session_scope(self.session_factory) as db:
            legacy = db.get(AppSetting, LEGACY_SETTINGS_KEY)
            if legacy is None or db.get(AppSetting, AI_PROFILES_KEY) is not None:
                return
            old: dict[str, Any] = legacy.value

        def key_of(slot: str, connection: dict[str, Any]) -> str | None:
            return self.secrets.get(slot, origin_of(connection["base_url"]))

        def add(slot: str, name: str, connection: dict[str, Any], key: str | None) -> str:
            """Identifier of the profile, shared by the modes which had the same settings."""
            values = {**connection, "keep_alive_seconds": old["keep_alive_seconds"]}
            for identifier, known in found.items():
                if known == (values, key):
                    return identifier
            found[slot] = (values, key)
            profiles.append({"id": slot, "name": name, **values})
            if key is not None and key_of(slot, connection) != key:
                copied[slot] = (key, origin_of(connection["base_url"]))
            return slot

        profiles: list[dict[str, Any]] = []
        found: dict[str, tuple[dict[str, Any], str | None]] = {}
        copied: dict[str, tuple[str, str] | None] = {}
        default = old["default"]
        default_key = key_of(LEGACY_DEFAULT_SLOT, default)
        add(LEGACY_DEFAULT_SLOT, "Paramétrage principal", default, default_key)
        modes: dict[str, str | None] = dict.fromkeys(MODES)
        for mode in MODES:
            entry = old["modes"][mode]
            if entry["use"] == "connection":
                connection, key = entry["connection"], key_of(mode, entry["connection"])
            elif entry["use"] == "model":
                override = {name: entry[name] for name in ("model", "context_tokens")}
                connection, key = {**default, **override}, default_key
            else:
                continue
            identifier = add(mode, MODE_LABELS[mode], connection, key)
            modes[mode] = None if identifier == LEGACY_DEFAULT_SLOT else identifier

        if copied:
            self.secrets.update(copied)
        with session_scope(self.session_factory) as db:
            value = {"active": LEGACY_DEFAULT_SLOT, "profiles": profiles, "modes": modes}
            db.add(AppSetting(key=AI_PROFILES_KEY, value=value))
            db.delete(db.get_one(AppSetting, LEGACY_SETTINGS_KEY))
        self.secrets.update({mode: None for mode in MODES if mode not in found})
        logger.info("Réglages IA repris", extra={"profiles": len(profiles)})

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------
    def _key(self, profile: dict[str, Any]) -> str | None:
        return self.secrets.get(profile["id"], origin_of(profile["base_url"]))

    def public(self) -> AiSettingsOut:
        stored = self._load()
        return AiSettingsOut(
            configured=bool(stored["profiles"]),
            active=stored["active"],
            profiles=[
                ProfileOut(
                    **profile,
                    host=host_of(profile["base_url"]),
                    key_saved=self._key(profile) is not None,
                )
                for profile in stored["profiles"]
            ],
            modes=stored["modes"],
        )

    def privacy(self) -> AiPrivacy:
        stored = self._load()
        if not stored["profiles"]:
            return AiPrivacy(configured=False, locality="machine")
        used = [
            _find(stored, stored["modes"][mode]["profile"] or stored["active"]) for mode in MODES
        ]
        # Folders linked to Open WebUI send their transcriptions there too.
        with session_scope(self.session_factory) as db:
            linked = set(
                db.scalars(select(Folder.profile_id).where(Folder.knowledge_id.is_not(None))).all()
            )
        used += [item for item in stored["profiles"] if item["id"] in linked]
        order: tuple[Locality, ...] = ("external", "unknown", "network", "machine")
        locality = min((item["locality"] for item in used), key=order.index)
        chat = stored["modes"]["chat"]
        return AiPrivacy(
            configured=True,
            locality=locality,
            hosts=sorted({host_of(item["base_url"]) for item in used}),
            outside_hosts=sorted(
                {
                    host_of(item["base_url"])
                    for item in used
                    if item["locality"] in {"external", "unknown"}
                }
            ),
            relay_host=(
                host_of(_find(stored, chat["profile"])["base_url"]) if chat["own_sources"] else None
            ),
        )

    def connection_for(self, mode: Mode) -> Connection:
        stored = self._load()
        if not stored["profiles"]:
            raise AiError(
                "Aucun modèle n'est configuré. Ouvrez les réglages IA.",
                code="ai_not_configured",
                status_code=409,
            )
        choice = stored["modes"][mode]
        return self._connection(
            _find(stored, choice["profile"] or stored["active"]),
            model=choice["model"],
            context_tokens=choice["context_tokens"],
            own_sources=mode == "chat" and choice["own_sources"],
        )

    def profile_connection(
        self, profile_id: str, model: str | None = None, knowledge_id: str | None = None
    ) -> Connection:
        """A saved profile, for Open WebUI: with a base, the chat uses it as its own sources."""
        return self._connection(
            _find(self._load(), profile_id),
            model=model,
            own_sources=knowledge_id is not None,
            knowledge_id=knowledge_id,
        )

    def _connection(
        self,
        profile: dict[str, Any],
        *,
        model: str | None = None,
        context_tokens: int | None = None,
        own_sources: bool = False,
        knowledge_id: str | None = None,
    ) -> Connection:
        return Connection(
            provider=profile["provider"],
            base_url=profile["base_url"],
            model=model or profile["model"],
            context_tokens=context_tokens or profile["context_tokens"],
            api_key=self._key(profile),
            allow_external=profile["locality"] in {"external", "unknown"},
            keep_alive_seconds=profile["keep_alive_seconds"],
            own_sources=own_sources,
            knowledge_id=knowledge_id,
        )

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------
    async def save(self, payload: ProfileIn, profile_id: str | None = None) -> AiSettingsOut:
        """Create a profile, or change the given one. The first one becomes active."""
        async with self._lock:
            stored = await asyncio.to_thread(self._load)
            previous = _find(stored, profile_id) if profile_id else None
            name = _clean_name(payload.name)
            if any(
                item is not previous and item["name"].casefold() == name.casefold()
                for item in stored["profiles"]
            ):
                raise AiError(
                    f"Un paramétrage s'appelle déjà « {name} ».",
                    code="ai_name_taken",
                    status_code=409,
                )
            base_url = normalise_base_url(payload.base_url, payload.provider)
            model = payload.model.strip()
            if not model:
                raise AiError("Choisissez un modèle.", code="ai_model_required", status_code=422)
            key = check_key(payload.api_key)
            profile = {
                "id": profile_id or str(uuid.uuid4()),
                "name": name,
                "provider": payload.provider,
                "base_url": base_url,
                "model": model,
                "context_tokens": payload.context_tokens,
                "keep_alive_seconds": payload.keep_alive_seconds,
                "locality": await _locality(base_url, payload.confirm_external),
            }

            def write() -> AiSettingsOut:
                dropped = False
                reset = _reset_choices(stored, previous, profile) if previous else []
                if key is not None:
                    self.secrets.update({profile["id"]: (key, origin_of(base_url))})
                elif payload.clear_api_key:
                    self.secrets.update({profile["id"]: None})
                elif previous and self._key(profile) is None:
                    # The key belongs to the old address: it is erased, not just hidden.
                    dropped = self._key(previous) is not None
                    self.secrets.update({profile["id"]: None})
                if previous is None:
                    stored["profiles"].append(profile)
                    stored["active"] = stored["active"] or profile["id"]
                else:
                    previous.update(profile)
                self._write(stored)
                result = self.public()
                result.key_dropped = dropped
                result.modes_reset = reset
                return result

            return await asyncio.to_thread(write)

    async def duplicate(self, profile_id: str) -> AiSettingsOut:
        """Copy a profile with its key, which never goes through the browser."""

        def write() -> AiSettingsOut:
            stored = self._load()
            source = _find(stored, profile_id)
            taken = {item["name"].casefold() for item in stored["profiles"]}
            number, name = 1, ""
            while not name or name.casefold() in taken:
                suffix = " (copie)" if number == 1 else f" (copie {number})"
                name = source["name"][: MAX_NAME_LENGTH - len(suffix)].rstrip() + suffix
                number += 1
            copied = {**source, "id": str(uuid.uuid4()), "name": name}
            key = self._key(source)
            if key is not None:
                self.secrets.update({copied["id"]: (key, origin_of(source["base_url"]))})
            stored["profiles"].insert(stored["profiles"].index(source) + 1, copied)
            self._write(stored)
            return self.public()

        async with self._lock:
            return await asyncio.to_thread(write)

    async def activate(self, profile_id: str, confirmed: bool) -> AiSettingsOut:
        return await self._use(profile_id, confirmed, None)

    async def assign(self, mode: Mode, payload: ModeIn) -> AiSettingsOut:
        """Give a mode its own profile and model, or let it follow the active one again."""
        choice = ModeSettings(**payload.model_dump(exclude={"confirm_external"}))
        choice.model = (choice.model or "").strip() or None
        if choice.own_sources and mode != "chat":
            raise AiError(
                "Seul le chat peut utiliser d'autres sources que la transcription.",
                code="ai_chat_only",
                status_code=422,
            )
        if choice.profile is None and (choice.model or choice.own_sources):
            raise AiError(
                "Choisissez d'abord un paramétrage pour ce mode.",
                code="ai_profile_required",
                status_code=422,
            )
        if (choice.model is None) != (choice.context_tokens is None):
            raise AiError(
                "Indiquez le modèle et sa taille de contexte.",
                code="ai_context_required",
                status_code=422,
            )
        return await self._use(choice.profile, payload.confirm_external, (mode, choice))

    async def _use(
        self, profile_id: str | None, confirmed: bool, target: tuple[Mode, ModeSettings] | None
    ) -> AiSettingsOut:
        async with self._lock:
            stored = await asyncio.to_thread(self._load)
            if profile_id is not None:
                profile = _find(stored, profile_id)
                # Checked again: the name may lead elsewhere since the profile was saved.
                profile["locality"] = await _locality(profile["base_url"], confirmed)
            if target is None:
                stored["active"] = profile_id
            else:
                mode, choice = target
                stored["modes"][mode] = choice.model_dump()
            await asyncio.to_thread(self._write, stored)
            return await asyncio.to_thread(self.public)

    async def delete(self, profile_id: str) -> AiSettingsOut:
        """Delete a profile and its key. Its modes follow the active profile again."""

        def write() -> AiSettingsOut:
            stored = self._load()
            profile = _find(stored, profile_id)
            if profile_id == stored["active"]:
                if len(stored["profiles"]) > 1:
                    raise AiError(
                        "Ce paramétrage est actif. Activez-en un autre avant de le supprimer.",
                        code="ai_profile_active",
                        status_code=409,
                    )
                stored["active"] = None
            stored["profiles"].remove(profile)
            for mode, choice in stored["modes"].items():
                if choice["profile"] == profile_id:
                    stored["modes"][mode] = _mode_entry(None)
            self.secrets.update({profile_id: None})
            self._write(stored)
            return self.public()

        async with self._lock:
            return await asyncio.to_thread(write)

    async def typed_connection(self, payload: ConnectionTestIn) -> Connection:
        base_url = normalise_base_url(payload.base_url, payload.provider)
        key = check_key(payload.api_key)
        if key is None and payload.profile and not payload.clear_api_key:
            key = await asyncio.to_thread(self.secrets.get, payload.profile, origin_of(base_url))
        return Connection(
            provider=payload.provider,
            base_url=base_url,
            model=payload.model.strip(),
            context_tokens=payload.context_tokens,
            api_key=key,
            allow_external=True,
        )
