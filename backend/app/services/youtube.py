"""Safe yt-dlp integration for YouTube imports.

Every subprocess receives an argument list (never a shell string). URLs are
validated against an allow-list of YouTube hosts before yt-dlp is invoked.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..config import Settings
from ..errors import YouTubeError

logger = logging.getLogger(__name__)

YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
ALLOWED_HOSTS = {"youtube.com", "youtu.be"}
TITLE_ILLEGAL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class YouTubeVideo:
    video_id: str
    canonical_url: str
    title: str
    duration: float | None
    webpage_url: str


@dataclass
class YouTubeDownload:
    path: Path
    video: YouTubeVideo
    # Set when YouTube refused the video stream and only the sound was downloaded.
    audio_only_reason: str | None = None


def extract_youtube_id(url: str) -> tuple[str, str]:
    """Validate a YouTube URL and return (video_id, canonical_url)."""
    raw = (url or "").strip()
    if len(raw) > 2048:
        raise YouTubeError("L'URL est trop longue.", code="invalid_url")
    try:
        parsed = urlparse(raw)
    except ValueError as exc:
        raise YouTubeError("L'URL YouTube est invalide.", code="invalid_url") from exc

    if parsed.scheme not in {"http", "https"}:
        raise YouTubeError("L'URL doit commencer par http:// ou https://.", code="invalid_url")
    if parsed.username or parsed.password:
        raise YouTubeError("Les identifiants dans l'URL ne sont pas autorisés.", code="invalid_url")
    if parsed.port not in {None, 80, 443}:
        raise YouTubeError("Le port de l'URL n'est pas autorisé.", code="invalid_url")

    host = (parsed.hostname or "").lower().rstrip(".")
    allowed = host in ALLOWED_HOSTS or host.endswith(".youtube.com")
    if not allowed:
        raise YouTubeError(
            "Seules les URL youtube.com et youtu.be sont acceptées.",
            code="host_not_allowed",
        )

    video_id: str | None = None
    if host == "youtu.be":
        parts = [part for part in parsed.path.split("/") if part]
        if parts:
            video_id = parts[0]
    elif parsed.path in {"/watch", "/watch/"}:
        video_id = (parse_qs(parsed.query).get("v") or [None])[0]
    else:
        match = re.match(r"^/(?:shorts|embed|live|v)/([^/?#]+)", parsed.path)
        if match:
            video_id = match.group(1)

    if not video_id or not YOUTUBE_ID_RE.match(video_id):
        raise YouTubeError(
            "Aucun identifiant de vidéo YouTube valide n'a été trouvé dans ce lien.",
            code="invalid_video_id",
        )
    return video_id, f"https://www.youtube.com/watch?v={video_id}"


def sanitise_title(title: str, fallback: str = "Vidéo YouTube") -> str:
    cleaned = TITLE_ILLEGAL_RE.sub(" ", title or "").strip()
    cleaned = " ".join(cleaned.split())
    return (cleaned or fallback)[:500]


def _base_command(settings: Settings) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--no-playlist",
        "--no-warnings",
        "--no-progress",
        "--no-part",
        "--no-mtime",
        "--socket-timeout",
        "30",
        "--retries",
        "3",
    ]
    node = shutil.which("node")
    if node:
        command += ["--js-runtimes", f"node:{node}"]
    if settings.youtube_cookies_file and settings.youtube_cookies_file.exists():
        command += ["--cookies", str(settings.youtube_cookies_file)]
    return command


def _video_refusal(stderr: str) -> str | None:
    """Why YouTube refused the video stream, when the sound alone may still be downloadable."""
    text = stderr.lower()
    if "sign in to confirm" in text or "not a bot" in text:
        return "vérification anti-robot"
    if "http error 403" in text or "403: forbidden" in text:
        return "accès refusé (HTTP 403)"
    if "requested format is not available" in text:
        return "format vidéo indisponible"
    return None


def _friendly_download_error(stderr: str) -> str:
    text = stderr.lower()
    if "private video" in text:
        return "Cette vidéo YouTube est privée et ne peut pas être téléchargée."
    if "members-only" in text or "join this channel" in text:
        return "Cette vidéo est réservée aux membres de la chaîne."
    if "age-restricted" in text or "confirm your age" in text:
        return "Cette vidéo est soumise à une restriction d'âge par YouTube."
    if "sign in to confirm" in text or "not a bot" in text:
        return (
            "YouTube demande une vérification anti-robot. Réessayez plus tard ou "
            "configurez un fichier de cookies YouTube."
        )
    if "video unavailable" in text or "not available" in text:
        return "Cette vidéo n'est pas disponible sur YouTube (supprimée ou bloquée)."
    if "copyright" in text:
        return "Cette vidéo est bloquée pour des raisons de droits d'auteur."
    if "unsupported url" in text:
        return "Ce lien YouTube n'est pas pris en charge."
    if "timed out" in text or "timeout" in text:
        return "Le téléchargement YouTube a expiré. Vérifiez la connexion et réessayez."
    if "http error 429" in text:
        return "YouTube limite temporairement les téléchargements. Réessayez dans quelques minutes."
    return "Le téléchargement de la vidéo YouTube a échoué."


def fetch_video_metadata(
    url: str, settings: Settings, *, timeout: int = 120
) -> YouTubeVideo:
    video_id, canonical_url = extract_youtube_id(url)
    command = _base_command(settings) + [
        "--skip-download",
        "--dump-single-json",
        canonical_url,
    ]
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise YouTubeError(
            "La récupération des informations YouTube a expiré.",
            code="youtube_timeout",
        ) from exc
    except OSError as exc:
        raise YouTubeError(
            "yt-dlp n'a pas pu être exécuté sur le serveur.",
            code="ytdlp_missing",
        ) from exc

    if result.returncode != 0:
        logger.warning(
            "yt-dlp metadata error",
            extra={"video_id": video_id, "stderr": result.stderr[-1500:]},
        )
        raise YouTubeError(_friendly_download_error(result.stderr), code="youtube_unavailable")
    try:
        payload: dict[str, Any] = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise YouTubeError(
            "yt-dlp a renvoyé une réponse inattendue pour cette vidéo.",
            code="youtube_invalid_response",
        ) from exc

    if payload.get("_type") == "playlist":
        raise YouTubeError("Les playlists ne sont pas prises en charge.", code="playlist_not_allowed")
    if payload.get("is_live"):
        raise YouTubeError("Les directs en cours ne sont pas pris en charge.", code="live_not_allowed")
    if payload.get("live_status") in {"is_live", "is_upcoming"}:
        raise YouTubeError("Les directs ne sont pas pris en charge.", code="live_not_allowed")

    duration: float | None = None
    try:
        if payload.get("duration") is not None:
            duration = float(payload["duration"])
    except (TypeError, ValueError):
        duration = None
    if duration is not None and duration > settings.max_duration_seconds:
        raise YouTubeError(
            f"Cette vidéo dure {duration / 60:.0f} minutes, au-delà de la limite de "
            f"{settings.max_duration_minutes} minutes.",
            code="duration_exceeded",
        )

    detected_id = str(payload.get("id") or video_id)
    if not YOUTUBE_ID_RE.match(detected_id):
        raise YouTubeError("YouTube a renvoyé un identifiant inattendu.", code="invalid_video_id")

    return YouTubeVideo(
        video_id=detected_id,
        canonical_url=f"https://www.youtube.com/watch?v={detected_id}",
        title=sanitise_title(str(payload.get("title") or "Vidéo YouTube")),
        duration=duration,
        webpage_url=str(payload.get("webpage_url") or canonical_url),
    )


def download_video(
    video: YouTubeVideo,
    destination: Path,
    settings: Settings,
    *,
    timeout: int = 60 * 60,
) -> YouTubeDownload:
    """Download the video; if YouTube refuses the video stream, download the sound alone, once."""
    destination.mkdir(parents=True, exist_ok=True)
    height = settings.max_youtube_height
    format_selector = (
        f"bv*[ext=mp4][height<={height}]+ba[ext=m4a]/"
        f"b[ext=mp4][height<={height}]/"
        f"bv*[height<={height}]+ba/"
        f"b[height<={height}]/b"
    )
    log_extra = {"video_id": video.video_id}
    logger.info("Téléchargement YouTube", extra={**log_extra, "max_height": height})
    result = _run_download(
        settings, video, destination, timeout, ["--merge-output-format", "mp4", "--format", format_selector]
    )
    reason = None
    if result.returncode != 0:
        logger.warning(
            "yt-dlp download error",
            extra={"video_id": video.video_id, "stderr": result.stderr[-2000:]},
        )
        reason = _video_refusal(result.stderr)
        if reason is None:
            _clean_directory(destination)
            raise YouTubeError(_friendly_download_error(result.stderr), code="youtube_unavailable")
        logger.warning("Vidéo YouTube refusée : repli sur le son seul", extra={**log_extra, "reason": reason})
        for partial in destination.glob("source.*"):
            partial.unlink(missing_ok=True)
        result = _run_download(settings, video, destination, timeout, ["--format", "ba[ext=m4a]/ba"])
        if result.returncode != 0:
            logger.warning(
                "yt-dlp audio download error",
                extra={"video_id": video.video_id, "stderr": result.stderr[-2000:]},
            )
            _clean_directory(destination)
            raise YouTubeError(_friendly_download_error(result.stderr), code="youtube_unavailable")

    candidates = [
        path
        for path in destination.glob("source.*")
        if path.is_file() and path.suffix not in {".part", ".ytdl", ".temp"}
    ]
    if not candidates:
        _clean_directory(destination)
        raise YouTubeError(
            "Le fichier téléchargé depuis YouTube est introuvable.",
            code="youtube_no_file",
        )
    path = max(candidates, key=lambda item: item.stat().st_size)
    if path.stat().st_size > settings.max_file_size_bytes:
        _clean_directory(destination)
        raise YouTubeError(
            f"La vidéo dépasse la limite de {settings.max_file_size_mb} Mo.",
            code="file_too_large",
        )
    if path.stat().st_size == 0:
        _clean_directory(destination)
        raise YouTubeError("Le fichier téléchargé est vide.", code="youtube_empty_file")
    logger.info(
        "YouTube téléchargé",
        extra={**log_extra, "path": "audio_only" if reason else "video"},
    )
    return YouTubeDownload(path=path, video=video, audio_only_reason=reason)


def _run_download(
    settings: Settings,
    video: YouTubeVideo,
    destination: Path,
    timeout: int,
    format_args: list[str],
) -> subprocess.CompletedProcess[str]:
    command = _base_command(settings) + [
        "--max-filesize",
        str(settings.max_file_size_bytes),
        *format_args,
        "--output",
        str(destination / "source.%(ext)s"),
        video.canonical_url,
    ]
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        _clean_directory(destination)
        raise YouTubeError(
            "Le téléchargement de la vidéo YouTube a expiré.",
            code="youtube_timeout",
        ) from exc
    except OSError as exc:
        _clean_directory(destination)
        raise YouTubeError(
            "yt-dlp n'a pas pu être exécuté sur le serveur.",
            code="ytdlp_missing",
        ) from exc


def _clean_directory(directory: Path) -> None:
    try:
        shutil.rmtree(directory, ignore_errors=True)
    except OSError:
        logger.warning("Impossible de nettoyer le répertoire YouTube", extra={"path": str(directory)})
