from __future__ import annotations

import logging
from pathlib import Path

import pytest

from app.services import media
from app.services.media import MediaInfo, prepare_playback, video_encoder

# Simulated ffmpeg: fails with any encoder named in $FAIL_ENCODERS, writes its output otherwise.
FAKE_FFMPEG = """#!/bin/sh
echo "$@" >> "$CALLS"
for arg in "$@"; do last="$arg"; case " $FAIL_ENCODERS " in *" $arg "*) echo "no device" >&2; exit 1;; esac; done
[ "$last" = "-" ] || echo data > "$last"
"""


@pytest.fixture()
def fake_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("ffmpeg", "ffprobe"):
        (bin_dir / name).write_text(FAKE_FFMPEG)
        (bin_dir / name).chmod(0o755)
    calls = tmp_path / "calls"
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("CALLS", str(calls))
    video_encoder.cache_clear()
    yield lambda fail="": monkeypatch.setenv("FAIL_ENCODERS", fail) or calls
    video_encoder.cache_clear()


@pytest.mark.parametrize(
    ("failing", "expected", "trials"),
    [
        ("", "h264_nvenc", 1),
        ("h264_nvenc", "h264_videotoolbox", 2),
        ("h264_nvenc h264_videotoolbox", "libx264", 2),
    ],
)
def test_encoder_is_the_first_that_really_encodes(fake_ffmpeg, failing: str, expected: str, trials: int) -> None:
    calls = fake_ffmpeg(failing)
    assert video_encoder() == expected
    assert video_encoder() == expected  # remembered: no second trial
    lines = calls.read_text().splitlines()
    assert len(lines) == trials and all("-f null -" in line for line in lines)


def _info() -> MediaInfo:
    return MediaInfo(
        duration=3.0, width=1920, height=1080, video_codec="av1", audio_codec="opus",
        has_video=True, has_audio=True, size=10, format_name="matroska,webm", container_extension=".webm",
    )  # fmt: skip


def test_failed_hardware_conversion_is_redone_with_libx264(fake_ffmpeg, tmp_path: Path, caplog) -> None:
    calls = fake_ffmpeg("")
    assert video_encoder() == "h264_nvenc"
    fake_ffmpeg("h264_nvenc")  # the GPU fails on this video only
    with caplog.at_level(logging.WARNING, logger=media.__name__):
        output, converted, encoder = prepare_playback(tmp_path / "source.webm", tmp_path, _info())
    assert converted and encoder == "libx264" and output.read_text() == "data\n"
    conversions = calls.read_text().splitlines()[1:]
    assert ["h264_nvenc" in c for c in conversions] == [True, False]
    assert "-crf 22 -pix_fmt yuv420p -c:a aac -b:a 160k -movflags +faststart" in conversions[1]
    assert "libx264" in caplog.text


def test_conversion_fails_when_libx264_fails_too(fake_ffmpeg, tmp_path: Path) -> None:
    fake_ffmpeg("h264_nvenc h264_videotoolbox libx264")
    with pytest.raises(media.MediaError):
        prepare_playback(tmp_path / "source.webm", tmp_path, _info())
