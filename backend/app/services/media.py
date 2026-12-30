"""FFmpeg / FFprobe media inspection, normalisation and subtitle generation."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import uuid
from array import array
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Iterable

from .engines import SegmentResult
from ..errors import MediaError

logger = logging.getLogger(__name__)

ACCEPTED_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}
BROWSER_SAFE_VIDEO_CODECS = {"h264"}
BROWSER_SAFE_AUDIO_CODECS = {"aac", "mp3"}


@dataclass
class MediaInfo:
    duration: float
    width: int | None
    height: int | None
    video_codec: str | None
    audio_codec: str | None
    has_video: bool
    has_audio: bool
    size: int
    format_name: str
    container_extension: str

    @property
    def resolution(self) -> str | None:
        if not self.width or not self.height:
            return None
        return f"{self.width}×{self.height}"


def require_ffmpeg() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise MediaError(
            "FFmpeg et FFprobe sont requis mais introuvables sur le serveur.",
            code="ffmpeg_missing",
        )


def validate_extension(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in ACCEPTED_EXTENSIONS:
        accepted = ", ".join(sorted(ext.removeprefix(".").upper() for ext in ACCEPTED_EXTENSIONS))
        raise MediaError(
            f"Format non pris en charge ({suffix or 'sans extension'}). Formats acceptés : {accepted}.",
            code="unsupported_format",
        )
    return suffix


def _run(command: list[str], *, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    require_ffmpeg()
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
        raise MediaError(
            "Le traitement du fichier a dépassé le temps imparti.",
            code="media_timeout",
        ) from exc
    except OSError as exc:
        raise MediaError(
            "Impossible d'exécuter FFmpeg sur le serveur.",
            code="ffmpeg_error",
        ) from exc


# H.264 yuv420p de qualité proche de libx264 crf 22 (SSIM mesuré sur un extrait testsrc).
VIDEO_ENCODERS: dict[str, list[str]] = {
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0"],
    "h264_videotoolbox": ["-c:v", "h264_videotoolbox", "-q:v", "60"],
    "libx264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"],
}


@cache
def video_encoder() -> str:
    """First encoder that really encodes a short clip here; libx264 otherwise.

    The list of ffmpeg encoders is not enough: h264_nvenc is listed even when the
    container lacks the `video` NVIDIA capability or the host has no GPU.
    """
    for name in ("h264_nvenc", "h264_videotoolbox"):
        command = [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=0.5",
            *VIDEO_ENCODERS[name], "-pix_fmt", "yuv420p", "-f", "null", "-",
        ]  # fmt: skip
        try:
            result = _run(command, timeout=30)
        except MediaError:
            continue
        if result.returncode == 0:
            logger.info("Encodeur vidéo matériel retenu", extra={"encoder": name})
            return name
        logger.info("Encodeur vidéo indisponible", extra={"encoder": name, "stderr": result.stderr[-300:]})
    logger.info("Encodeur vidéo retenu", extra={"encoder": "libx264"})
    return "libx264"


def probe_media(path: Path) -> MediaInfo:
    if not path.exists() or not path.is_file():
        raise MediaError("Le fichier vidéo est introuvable.", code="file_missing")
    size = path.stat().st_size
    if size <= 0:
        raise MediaError("Le fichier est vide ou incomplet.", code="empty_file")

    command = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    result = _run(command, timeout=90)
    if result.returncode != 0:
        logger.warning("FFprobe a rejeté le fichier", extra={"stderr": result.stderr[-1000:]})
        raise MediaError(
            "Le fichier semble corrompu ou n'est pas une vidéo lisible.",
            code="invalid_media",
        )
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("Impossible d'analyser les métadonnées du fichier.", code="invalid_media") from exc

    streams: list[dict[str, Any]] = payload.get("streams") or []
    fmt: dict[str, Any] = payload.get("format") or {}
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)

    duration_raw = fmt.get("duration") or (video or {}).get("duration") or (audio or {}).get("duration")
    try:
        duration = float(duration_raw)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        raise MediaError(
            "La durée de la vidéo n'a pas pu être déterminée.",
            code="invalid_duration",
        )

    width = _as_int((video or {}).get("width"))
    height = _as_int((video or {}).get("height"))
    return MediaInfo(
        duration=round(duration, 3),
        width=width,
        height=height,
        video_codec=(video or {}).get("codec_name"),
        audio_codec=(audio or {}).get("codec_name"),
        has_video=video is not None,
        has_audio=audio is not None,
        size=size,
        format_name=str(fmt.get("format_name") or ""),
        container_extension=path.suffix.lower(),
    )


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def prepare_playback(
    source: Path, output_dir: Path, info: MediaInfo
) -> tuple[Path, bool, str | None]:
    """Return a browser-friendly playback file, whether it was converted, the video encoder used.

    H.264/AAC files are never re-encoded. MP4 files are served directly; MKV and
    MOV containers are remuxed when codecs are already compatible.
    """
    is_mp4 = info.container_extension == ".mp4" and "mp4" in info.format_name
    codecs_safe = (
        info.video_codec in BROWSER_SAFE_VIDEO_CODECS
        and (not info.has_audio or info.audio_codec in BROWSER_SAFE_AUDIO_CODECS)
    )
    if is_mp4 and codecs_safe:
        logger.info("Vidéo déjà compatible : aucun réencodage", extra={"file": source.name})
        return source, False, None

    output = output_dir / ("playback.mp4" if info.has_video else "playback.m4a")
    encoder = video_encoder() if info.has_video and not codecs_safe else None
    result = _convert(source, output, info, codecs_safe, encoder)
    if encoder not in (None, "libx264") and not _converted(result, output):
        logger.warning(
            "Échec de l'encodeur matériel : nouvel essai avec libx264",
            extra={"encoder": encoder, "stderr": result.stderr[-1000:]},
        )
        encoder = "libx264"
        result = _convert(source, output, info, codecs_safe, encoder)
    if not _converted(result, output):
        logger.error("Échec de conversion FFmpeg", extra={"stderr": result.stderr[-3000:]})
        output.unlink(missing_ok=True)
        raise MediaError(
            "La conversion de la vidéo pour le lecteur web a échoué.",
            code="conversion_failed",
        )
    return output, True, encoder


def _converted(result: subprocess.CompletedProcess[str], output: Path) -> bool:
    return result.returncode == 0 and output.exists() and output.stat().st_size > 0


def _convert(
    source: Path, output: Path, info: MediaInfo, codecs_safe: bool, encoder: str | None
) -> subprocess.CompletedProcess[str]:
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", str(source)]
    if info.has_video:
        command += ["-map", "0:v:0", "-map", "0:a:0?"]
    else:
        command += ["-map", "0:a:0", "-vn"]

    if codecs_safe and not info.has_video:
        command += ["-c:a", "copy"]
    elif not info.has_video:
        command += ["-c:a", "aac", "-b:a", "160k"]
    elif codecs_safe:
        # Compatible codecs in an incompatible container: a simple remux is enough.
        command += ["-c", "copy"]
    else:
        command += [*VIDEO_ENCODERS[encoder or "libx264"], "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
    command += ["-movflags", "+faststart", str(output)]

    logger.info(
        "Préparation d'une version lisible",
        extra={"source": source.name, "remux": codecs_safe, "output": output.name, "encoder": encoder},
    )
    return _run(command, timeout=60 * 60 * 4)


def extract_audio(video: Path, output: Path) -> Path:
    command = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(video),
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(output),
    ]
    logger.info("Extraction de l'audio 16 kHz mono", extra={"source": str(video)})
    result = _run(command, timeout=60 * 60 * 2)
    if result.returncode != 0 or not output.exists() or output.stat().st_size <= 44:
        logger.error("Échec de l'extraction audio", extra={"stderr": result.stderr[-3000:]})
        output.unlink(missing_ok=True)
        raise MediaError(
            "Impossible d'extraire la piste audio de cette vidéo.",
            code="audio_extraction_failed",
        )
    return output


# Waveform under the player: one peak per 1/PEAKS_PER_SECOND s, from the sound decoded at 8 kHz.
PEAKS_PER_SECOND = 25
PEAKS_SAMPLE_RATE = 8000


def compute_peaks(media: Path, output: Path) -> Path:
    """Write the waveform of `media` to `output`: one byte per peak, 255 for the loudest."""
    require_ffmpeg()
    command = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
        "-i", str(media), "-map", "0:a:0", "-vn", "-ac", "1",
        "-ar", str(PEAKS_SAMPLE_RATE), "-f", "s16le", "-",
    ]
    bucket = PEAKS_SAMPLE_RATE // PEAKS_PER_SECOND
    peaks = array("H")
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except OSError as exc:
        raise MediaError("Impossible d'exécuter FFmpeg sur le serveur.", code="ffmpeg_error") from exc
    assert process.stdout is not None
    with process:
        # Whole buckets per read; the last one may be partial.
        while chunk := process.stdout.read(bucket * 2 * 1000):
            samples = array("h")
            samples.frombytes(chunk[: len(chunk) - len(chunk) % 2])
            for start in range(0, len(samples), bucket):
                part = samples[start : start + bucket]
                peaks.append(max(max(part), -min(part), 0) if part else 0)
    if process.returncode != 0 or not peaks:
        raise MediaError("Aucune piste audio lisible dans ce fichier.", code="no_audio")
    loudest = max(peaks) or 1
    temporary = output.with_name(f"{output.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_bytes(bytes(min(255, round(peak * 255 / loudest)) for peak in peaks))
    os.replace(temporary, output)
    return output


def generate_thumbnail(video: Path, output: Path, duration: float) -> Path | None:
    if duration <= 0:
        return None
    candidates = [min(3.0, duration * 0.1), max(0.0, duration * 0.5), 0.0]
    for offset in candidates:
        command = [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-y",
            "-ss",
            f"{offset:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-vf",
            "scale='min(960,iw)':-2",
            "-q:v",
            "3",
            str(output),
        ]
        result = _run(command, timeout=120)
        if result.returncode == 0 and output.exists() and output.stat().st_size > 0:
            return output
    logger.warning("Impossible de générer une miniature", extra={"video": str(video)})
    output.unlink(missing_ok=True)
    return None


def format_srt_timestamp(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


SRT_LINE_CHARS = 42


def _srt_lines(text: str, extra: int = 0) -> str:
    """Balance a cue over two lines; a longer uncut segment stays on one line.

    `extra`: characters of the name of the speaker, which the cut of the cues did not count.
    """
    if not SRT_LINE_CHARS < len(text) <= 2 * SRT_LINE_CHARS + extra:
        return text
    spaces = [index for index, char in enumerate(text) if char == " "]
    if not spaces:
        return text
    middle = min(spaces, key=lambda index: abs(len(text) - 2 * index))
    return f"{text[:middle]}\n{text[middle + 1 :]}"


def build_srt(
    segments: Iterable[SegmentResult], turns: dict[int, list[tuple[str, str]]] | None = None
) -> str:
    """`turns`: who says what in each segment, by position. A name is shown when it changes."""
    blocks: list[str] = []
    speaker = None
    for index, segment in enumerate(segments, start=1):
        text = " ".join(segment.text.split())
        if not text:
            continue
        shown = []
        for name, said in (turns or {}).get(index - 1, [(None, text)]):
            prefix = "" if name == speaker or name is None else f"{name} : "
            shown.append(_srt_lines(prefix + said, len(prefix)))
            speaker = name
        blocks.append(
            f"{index}\n"
            f"{format_srt_timestamp(segment.start)} --> {format_srt_timestamp(segment.end)}\n"
            f"{'\n'.join(shown)}\n"
        )
    return "\n".join(blocks).strip() + ("\n" if blocks else "")


def write_srt(path: Path, segments: Iterable[SegmentResult]) -> None:
    path.write_text(build_srt(segments), encoding="utf-8")


def build_transcript_text(segments: Iterable[SegmentResult]) -> str:
    return "\n".join(" ".join(segment.text.split()) for segment in segments if segment.text.strip())


def remove_path(path: Path | None) -> None:
    if path is None:
        return
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Impossible de supprimer un fichier", extra={"path": str(path)})


def cleanup_empty_parents(path: Path, stop: Path) -> None:
    current = path
    stop = stop.resolve()
    while current.resolve() != stop and stop in current.resolve().parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent
