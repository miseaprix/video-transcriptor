"""Typed application configuration, driven by environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings.

    Every value can be overridden with an environment variable of the same
    name. Relative paths are resolved from the process working directory.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Branding
    app_name: str = "Transcribe"
    app_tagline: str = "Studio de transcription"
    brand_primary: str = "#5955E8"
    brand_secondary: str = "#8CA8F7"
    brand_soft: str = "#EEEDFF"
    brand_ink: str = "#17172D"
    brand_logo_url: str = ""

    # Storage
    data_dir: Path = Path("./data")
    media_dir: Path | None = None
    database_url: str | None = None
    frontend_dist: Path | None = None
    # Models which tell voices apart; installed with the application, never downloaded by it.
    voice_models_dir: Path | None = None

    # Limits
    max_file_size_mb: int = Field(default=2048, ge=1, le=102_400)
    max_duration_minutes: int = Field(default=180, ge=1, le=1_440)
    upload_chunk_size: int = Field(default=4 * 1024 * 1024, ge=65_536)
    max_youtube_height: int = Field(default=1080, ge=144, le=4_320)

    # Whisper
    whisper_engine: Literal["auto", "faster-whisper", "mlx-whisper"] = "auto"
    whisper_model: str = "auto"
    whisper_language: str = "auto"
    whisper_compute_type: str = "auto"
    whisper_beam_size: int = Field(default=5, ge=1, le=10)
    whisper_vad: bool = True
    hf_home: Path | None = None
    youtube_cookies_file: Path | None = None

    # Jobs
    max_concurrent_jobs: int = Field(default=1, ge=1, le=4)
    temp_retention_hours: int = Field(default=24, ge=1, le=720)
    model_warmup: bool = False

    # AI features: the model server itself is configured in the interface.
    ai_max_concurrent_jobs: int = Field(default=1, ge=1, le=4)
    ai_silence_timeout_seconds: float = Field(default=300.0, gt=0, le=3_600)
    ai_request_timeout_seconds: float = Field(default=900.0, gt=0, le=7_200)
    # Copies sent to Open WebUI: wait after a change, so that several are sent at once, and
    # first delay before a new attempt, doubled each time.
    knowledge_delay_seconds: float = Field(default=5.0, ge=0, le=600)
    knowledge_retry_seconds: float = Field(default=30.0, ge=0, le=3_600)

    # Server
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"
    log_json: bool = True
    log_file: Path | None = None
    log_file_max_mb: int = Field(default=10, ge=1, le=1_024)
    log_file_backups: int = Field(default=5, ge=1, le=100)
    transcription_heartbeat_seconds: float = Field(default=30.0, gt=0, le=3_600)
    db_echo: bool = False
    public_base_url: str = ""

    @field_validator(
        "media_dir",
        "frontend_dist",
        "hf_home",
        "youtube_cookies_file",
        "log_file",
        "voice_models_dir",
        mode="before",
    )
    @classmethod
    def blank_path_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def blank_database_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("whisper_engine", mode="before")
    @classmethod
    def normalise_engine(cls, value: str) -> str:
        return (value or "auto").strip().lower()

    @field_validator("whisper_model", mode="before")
    @classmethod
    def normalise_model(cls, value: str) -> str:
        return (value or "auto").strip()

    @field_validator("log_level", mode="before")
    @classmethod
    def normalise_log_level(cls, value: str) -> str:
        return (value or "INFO").upper()

    @model_validator(mode="after")
    def resolve_paths(self) -> "Settings":
        self.data_dir = self.data_dir.expanduser().resolve()
        self.media_dir = (
            (self.media_dir.expanduser().resolve() if self.media_dir else self.data_dir / "media")
        )
        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir / 'transcribe.db'}"
        self.database_url = _normalise_database_url(self.database_url, self.data_dir)
        self.voice_models_dir = (
            self.voice_models_dir.expanduser().resolve()
            if self.voice_models_dir
            else self.data_dir / "voice-models"
        )
        if self.hf_home:
            self.hf_home = self.hf_home.expanduser().resolve()
        if self.frontend_dist:
            self.frontend_dist = self.frontend_dist.expanduser().resolve()
        if self.youtube_cookies_file:
            self.youtube_cookies_file = self.youtube_cookies_file.expanduser().resolve()
        if self.log_file:
            # Like a relative SQLite path, a relative log path lives in DATA_DIR.
            self.log_file = (self.data_dir / self.log_file.expanduser()).resolve()
        return self

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def max_duration_seconds(self) -> int:
        return self.max_duration_minutes * 60

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        return origins or ["http://localhost:5173"]

    @property
    def database_path(self) -> Path | None:
        url = self.database_url or ""
        if url.startswith("sqlite:///"):
            return Path(url.removeprefix("sqlite:///"))
        return None

    def ensure_directories(self) -> None:
        assert self.media_dir is not None
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        (self.media_dir / ".tmp").mkdir(parents=True, exist_ok=True)
        (self.media_dir / "transcriptions").mkdir(parents=True, exist_ok=True)
        db_path = self.database_path
        if db_path is not None:
            db_path.parent.mkdir(parents=True, exist_ok=True)


def _normalise_database_url(url: str, data_dir: Path) -> str:
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgres://")
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgresql://")

    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        raw = url.removeprefix("sqlite:///")
        path = Path(raw)
        if not path.is_absolute():
            path = (data_dir / path).resolve()
        return f"sqlite:///{path}"
    return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
