"""Automatic Whisper engine detection and local transcription adapters.

Priority:
1. faster-whisper on an NVIDIA CUDA GPU;
2. mlx-whisper on Apple Silicon;
3. faster-whisper on CPU.
"""

from __future__ import annotations

import gc
import importlib
import importlib.util
import logging
import os
import platform
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import Settings
from ..errors import EngineUnavailableError
from .vocabulary import build_prompt, fit_terms, prompt_every_window

logger = logging.getLogger(__name__)

FASTER_REPOS: dict[str, str] = {
    "tiny": "Systran/faster-whisper-tiny",
    "tiny.en": "Systran/faster-whisper-tiny.en",
    "base": "Systran/faster-whisper-base",
    "base.en": "Systran/faster-whisper-base.en",
    "small": "Systran/faster-whisper-small",
    "small.en": "Systran/faster-whisper-small.en",
    "medium": "Systran/faster-whisper-medium",
    "medium.en": "Systran/faster-whisper-medium.en",
    "large-v1": "Systran/faster-whisper-large-v1",
    "large-v2": "Systran/faster-whisper-large-v2",
    "large-v3": "Systran/faster-whisper-large-v3",
    "large": "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "distil-small.en": "Systran/faster-distil-whisper-small.en",
    "distil-medium.en": "Systran/faster-distil-whisper-medium.en",
    "distil-large-v2": "Systran/faster-distil-whisper-large-v2",
    "distil-large-v3": "Systran/faster-distil-whisper-large-v3",
}

ENGINE_LABELS = {
    "faster-whisper-cuda": "Faster Whisper · CUDA",
    "mlx-whisper": "MLX Whisper",
    "faster-whisper-cpu": "Faster Whisper · CPU",
}


class EngineError(Exception):
    """Raised when a transcription cannot be produced."""


@dataclass
class EngineChoice:
    engine: str
    device: str
    label: str
    model: str
    compute_type: str
    reason: str
    available: bool = True


@dataclass
class SegmentResult:
    start: float
    end: float
    text: str
    words: list[dict[str, Any]] | None = None


@dataclass
class TranscriptionResult:
    segments: list[SegmentResult] = field(default_factory=list)
    language: str = "und"
    language_probability: float | None = None
    engine: str = ""
    model: str = ""
    vocabulary: list[str] = field(default_factory=list)


@dataclass
class CandidateInfo:
    id: str
    label: str
    available: bool
    detail: str


def _module_exists(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


@contextmanager
def _mlx_vocabulary(repo: str, terms: list[str]) -> Iterator[list[str]]:
    """Hint the terms to the cached MLX model; yields those which fit."""
    if not terms:
        yield []
        return
    import mlx.core as mx
    from mlx_whisper.tokenizer import get_tokenizer

    # ``mlx_whisper.transcribe`` is also the name of the exported function.
    holder = importlib.import_module("mlx_whisper.transcribe").ModelHolder
    model = holder.get_model(repo, mx.float16)
    tokenizer = get_tokenizer(model.is_multilingual, num_languages=model.num_languages)
    kept = fit_terms(terms, lambda text: len(tokenizer.encode(text)))
    original = model.decode
    model.decode = prompt_every_window(original, kept) if kept else original
    try:
        yield kept
    finally:
        model.decode = original


def _cuda_device_count() -> int:
    if not _module_exists("ctranslate2"):
        return 0
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:  # pragma: no cover - depends on host drivers
        logger.warning("Impossible de détecter CUDA", exc_info=True)
        return 0


def _is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _cache_roots(settings: Settings) -> list[Path]:
    roots: list[Path] = []
    if settings.hf_home:
        roots.append(settings.hf_home / "hub")
        roots.append(settings.hf_home)
    env_hub = os.environ.get("HUGGINGFACE_HUB_CACHE") or os.environ.get("HF_HUB_CACHE")
    if env_hub:
        roots.append(Path(env_hub).expanduser())
    env_home = os.environ.get("HF_HOME")
    if env_home:
        roots.append(Path(env_home).expanduser() / "hub")
    roots.append(Path.home() / ".cache" / "huggingface" / "hub")
    seen: set[Path] = set()
    unique: list[Path] = []
    for root in roots:
        if root not in seen:
            seen.add(root)
            unique.append(root)
    return unique


def _repo_snapshot_cached(settings: Settings, repo_id: str, payload_names: tuple[str, ...]) -> Path | None:
    repo_key = repo_id.replace("/", "--")
    for root in _cache_roots(settings):
        repo_dir = root / f"models--{repo_key}"
        snapshots = repo_dir / "snapshots"
        if not snapshots.is_dir():
            continue
        for snapshot in sorted(snapshots.iterdir(), reverse=True):
            if not snapshot.is_dir():
                continue
            if all((snapshot / name).exists() for name in payload_names):
                return snapshot
    return None


def _local_model_cached(model: str) -> Path | None:
    path = Path(model).expanduser()
    if not path.is_dir():
        return None
    has_config = (path / "config.json").exists()
    has_weights = any(
        (path / name).exists()
        for name in ("model.bin", "weights.safetensors", "model.safetensors")
    )
    return path if has_config and has_weights else None


class EngineManager:
    """Detects the best backend once and loads models lazily."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._choice: EngineChoice | None = None
        self._faster_model: Any = None
        self._faster_model_key: str | None = None
        self._transcribe_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._model_downloading = False
        self._last_error: str | None = None
        self._on_change: Callable[[], None] | None = None

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------
    def _candidates(self) -> tuple[list[CandidateInfo], bool, bool]:
        cuda = _cuda_device_count()
        faster = _module_exists("faster_whisper") and _module_exists("ctranslate2")
        mlx = _is_apple_silicon() and _module_exists("mlx_whisper")
        candidates = [
            CandidateInfo(
                id="faster-whisper-cuda",
                label="Faster Whisper · CUDA",
                available=faster and cuda > 0,
                detail=(
                    f"{cuda} GPU CUDA détecté(s)"
                    if faster and cuda > 0
                    else "Aucun GPU NVIDIA CUDA détecté"
                    if faster
                    else "faster-whisper non installé"
                ),
            ),
            CandidateInfo(
                id="mlx-whisper",
                label="MLX Whisper",
                available=mlx,
                detail=(
                    "Apple Silicon / Metal disponible"
                    if mlx
                    else "Réservé aux Mac Apple Silicon"
                ),
            ),
            CandidateInfo(
                id="faster-whisper-cpu",
                label="Faster Whisper · CPU",
                available=faster,
                detail=(
                    "Repli processeur disponible"
                    if faster
                    else "faster-whisper non installé"
                ),
            ),
        ]
        return candidates, faster, mlx

    def _default_model(self, engine: str) -> str:
        if engine == "mlx-whisper":
            return "mlx-community/whisper-large-v3-turbo"
        if engine == "faster-whisper-cuda":
            return "large-v3"
        return "medium"

    def choose(self, *, refresh: bool = False) -> EngineChoice:
        if self._choice is not None and not refresh:
            return self._choice

        candidates, faster, mlx = self._candidates()
        by_id = {candidate.id: candidate for candidate in candidates}
        requested = self.settings.whisper_engine
        requested = requested if requested != "auto" else "auto"

        if requested == "mlx-whisper":
            choice_id = "mlx-whisper"
            reason = "Moteur forcé par configuration (MLX Whisper)."
        elif requested == "faster-whisper":
            if _cuda_device_count() > 0:
                choice_id = "faster-whisper-cuda"
                reason = "Moteur forcé par configuration (faster-whisper CUDA)."
            else:
                choice_id = "faster-whisper-cpu"
                reason = "Moteur forcé par configuration (faster-whisper CPU)."
        elif by_id["faster-whisper-cuda"].available:
            choice_id = "faster-whisper-cuda"
            reason = "GPU NVIDIA CUDA détecté : accélération matérielle activée."
        elif by_id["mlx-whisper"].available:
            choice_id = "mlx-whisper"
            reason = "Apple Silicon détecté : moteur MLX accéléré par Metal."
        elif by_id["faster-whisper-cpu"].available:
            choice_id = "faster-whisper-cpu"
            reason = "Aucun accélérateur détecté : repli sur le processeur."
        else:
            raise EngineUnavailableError(
                "Aucun moteur de transcription installé. Installez faster-whisper "
                "ou mlx-whisper, puis redémarrez l'application.",
                extra={"candidates": [candidate.__dict__ for candidate in candidates]},
            )

        candidate = by_id[choice_id]
        if not candidate.available:
            raise EngineUnavailableError(
                f"Le moteur demandé ({choice_id}) n'est pas disponible sur cette machine.",
                extra={"candidates": [item.__dict__ for item in candidates]},
            )

        configured_model = self.settings.whisper_model.strip()
        model = configured_model if configured_model and configured_model != "auto" else self._default_model(
            choice_id
        )
        if choice_id == "faster-whisper-cuda":
            compute_type = (
                self.settings.whisper_compute_type
                if self.settings.whisper_compute_type != "auto"
                else "float16"
            )
            device = "cuda"
        elif choice_id == "mlx-whisper":
            compute_type = "float16"
            device = "metal"
        else:
            compute_type = (
                self.settings.whisper_compute_type
                if self.settings.whisper_compute_type != "auto"
                else "int8"
            )
            device = "cpu"

        self._choice = EngineChoice(
            engine=choice_id,
            device=device,
            label=ENGINE_LABELS[choice_id],
            model=model,
            compute_type=compute_type,
            reason=reason,
        )
        logger.info(
            "Moteur Whisper sélectionné",
            extra={
                "engine": choice_id,
                "device": device,
                "model": model,
                "compute_type": compute_type,
            },
        )
        return self._choice

    def set_change_callback(self, callback: Callable[[], None]) -> None:
        self._on_change = callback

    def _notify_change(self) -> None:
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:  # pragma: no cover - notification must never break jobs
                logger.debug("Erreur de notification du moteur", exc_info=True)

    # ------------------------------------------------------------------
    # Status / cache
    # ------------------------------------------------------------------
    def _cached_path(self, engine_id: str, model: str) -> Path | None:
        local = _local_model_cached(model)
        if local:
            return local
        if engine_id == "mlx-whisper":
            return _repo_snapshot_cached(self.settings, model, ("config.json", "weights.safetensors"))
        if engine_id in {"faster-whisper-cuda", "faster-whisper-cpu"}:
            repo = FASTER_REPOS.get(model, model if "/" in model else None)
            if not repo:
                return None
            return _repo_snapshot_cached(self.settings, repo, ("config.json", "model.bin"))
        return None

    def model_cached(self, choice: EngineChoice | None = None) -> bool:
        choice = choice or self.choose()
        return self._cached_path(choice.engine, choice.model) is not None

    def status(self) -> dict[str, Any]:
        try:
            choice = self.choose(refresh=False)
            cached_path = self._cached_path(choice.engine, choice.model)
            candidates, _, _ = self._candidates()
            with self._state_lock:
                downloading = self._model_downloading
            status = "downloading" if downloading else ("cached" if cached_path else "not_cached")
            return {
                "engine": choice.engine,
                "engine_label": choice.label,
                "device": choice.device,
                "available": True,
                "model": choice.model,
                "compute_type": choice.compute_type,
                "model_cached": cached_path is not None,
                "model_status": status,
                "cache_path": str(cached_path) if cached_path else None,
                "reason": choice.reason,
                "forced": self.settings.whisper_engine,
                "candidates": [candidate.__dict__ for candidate in candidates],
                "local_only": True,
                "last_error": self._last_error,
            }
        except EngineUnavailableError as exc:
            candidates: list[dict[str, Any]] = []
            try:
                candidates = [
                    candidate.__dict__ for candidate in self._candidates()[0]
                ]
            except Exception:
                pass
            return {
                "engine": "unavailable",
                "engine_label": "Moteur indisponible",
                "device": "none",
                "available": False,
                "model": self.settings.whisper_model,
                "compute_type": "none",
                "model_cached": False,
                "model_status": "unavailable",
                "cache_path": None,
                "reason": exc.message,
                "forced": self.settings.whisper_engine,
                "candidates": candidates,
                "local_only": True,
                "last_error": str(exc.message),
            }

    # ------------------------------------------------------------------
    # Transcription
    # ------------------------------------------------------------------
    def transcribe(
        self,
        audio_path: Path,
        *,
        vocabulary: list[str] | None = None,
        on_position: Callable[[float], None] | None = None,
    ) -> TranscriptionResult:
        choice = self.choose()
        terms = vocabulary or []
        cached = self._cached_path(choice.engine, choice.model) is not None
        with self._state_lock:
            self._model_downloading = not cached
            self._last_error = None
        self._notify_change()
        if not cached:
            logger.info(
                "Premier usage : téléchargement du modèle Whisper",
                extra={"engine": choice.engine, "model": choice.model},
            )

        try:
            with self._transcribe_lock:
                if choice.engine == "mlx-whisper":
                    result = self._transcribe_mlx(audio_path, choice, terms)
                else:
                    result = self._transcribe_faster(audio_path, choice, terms, on_position)
            result.engine = choice.label
            result.model = choice.model
            return result
        except EngineUnavailableError:
            raise
        except Exception as exc:
            self._last_error = str(exc)
            logger.exception(
                "Échec de la transcription",
                extra={"engine": choice.engine, "model": choice.model},
            )
            raise EngineError(
                f"La transcription a échoué avec {choice.label}. "
                "Vérifiez les ressources de la machine et les logs du serveur."
            ) from exc
        finally:
            with self._state_lock:
                self._model_downloading = False
            self._notify_change()

    def _transcribe_mlx(
        self, audio_path: Path, choice: EngineChoice, terms: list[str]
    ) -> TranscriptionResult:
        import mlx_whisper  # type: ignore[import-not-found]

        params: dict[str, Any] = {
            "path_or_hf_repo": choice.model,
            "word_timestamps": True,
            "condition_on_previous_text": False,
            "verbose": None,
        }
        language = self.settings.whisper_language.strip()
        if language and language != "auto":
            params["language"] = language

        with _mlx_vocabulary(choice.model, terms) as kept:
            raw = mlx_whisper.transcribe(str(audio_path), **params)
        segments = self._normalise_segments(raw.get("segments", []))
        if not segments:
            raise EngineError("Aucun segment de parole n'a été détecté dans l'audio.")
        return TranscriptionResult(
            segments=segments,
            language=str(raw.get("language") or (language if language != "auto" else "und")),
            language_probability=None,
            vocabulary=kept,
        )

    def _transcribe_faster(
        self,
        audio_path: Path,
        choice: EngineChoice,
        terms: list[str],
        on_position: Callable[[float], None] | None,
    ) -> TranscriptionResult:
        from faster_whisper import WhisperModel

        model_key = f"{choice.model}:{choice.device}:{choice.compute_type}"
        if self._faster_model is None or self._faster_model_key != model_key:
            if self._faster_model is not None:
                self._faster_model = None
                gc.collect()
            logger.info(
                "Chargement du modèle faster-whisper",
                extra={"model": choice.model, "device": choice.device},
            )
            self._faster_model = WhisperModel(
                choice.model,
                device=choice.device,
                compute_type=choice.compute_type,
                num_workers=1,
            )
            self._faster_model_key = model_key

        language = self.settings.whisper_language.strip()
        kwargs: dict[str, Any] = {
            "beam_size": self.settings.whisper_beam_size,
            "word_timestamps": True,
            "condition_on_previous_text": False,
            "vad_filter": self.settings.whisper_vad,
            "without_timestamps": False,
        }
        if language and language != "auto":
            kwargs["language"] = language
        if self.settings.whisper_vad:
            kwargs["vad_parameters"] = {"min_silence_duration_ms": 500}

        # ``hotwords`` is repeated in every window, unlike ``initial_prompt``.
        tokenizer = self._faster_model.hf_tokenizer
        kept = fit_terms(
            terms, lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids)
        )
        if kept:
            kwargs["hotwords"] = build_prompt(kept)

        raw_segments, info = self._faster_model.transcribe(str(audio_path), **kwargs)
        segments: list[SegmentResult] = []
        for item in raw_segments:
            # faster-whisper yields segments as they are decoded: the position is real.
            if on_position is not None:
                on_position(float(item.end))
            text = (item.text or "").strip()
            if not text:
                continue
            words: list[dict[str, Any]] = []
            for word in getattr(item, "words", None) or []:
                words.append(
                    {
                        "word": word.word,
                        "start": float(word.start),
                        "end": float(word.end),
                        "probability": float(word.probability)
                        if word.probability is not None
                        else None,
                    }
                )
            segments.append(
                SegmentResult(
                    start=float(item.start),
                    end=float(item.end),
                    text=text,
                    words=words or None,
                )
            )
        if not segments:
            raise EngineError("Aucun segment de parole n'a été détecté dans l'audio.")
        return TranscriptionResult(
            segments=segments,
            language=str(info.language or "und"),
            language_probability=float(info.language_probability)
            if info.language_probability is not None
            else None,
            vocabulary=kept,
        )

    @staticmethod
    def _normalise_segments(raw_segments: list[dict[str, Any]]) -> list[SegmentResult]:
        segments: list[SegmentResult] = []
        last_end = 0.0
        for item in raw_segments:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            try:
                start = max(0.0, float(item.get("start", last_end)))
                end = max(start, float(item.get("end", start)))
            except (TypeError, ValueError):
                continue
            words: list[dict[str, Any]] = []
            for word in item.get("words") or []:
                try:
                    words.append(
                        {
                            "word": str(word.get("word", "")),
                            "start": float(word.get("start", start)),
                            "end": float(word.get("end", end)),
                            "probability": word.get("probability"),
                        }
                    )
                except (TypeError, ValueError):
                    continue
            segments.append(SegmentResult(start=start, end=end, text=text, words=words or None))
            last_end = end
        return segments
