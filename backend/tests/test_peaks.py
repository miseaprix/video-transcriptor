"""Waveform under the player: peaks computed once from the playable file, kept beside it."""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.database import session_scope
from app.models import Transcription


def _synthetic(path: Path, *inputs: str) -> Path:
    """A synthetic sound, never a real meeting: `inputs` are lavfi sources played one after another."""
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-y"]
    for source in inputs:
        command += ["-f", "lavfi", "-i", source]
    if len(inputs) > 1:
        command += ["-filter_complex", f"concat=n={len(inputs)}:v=0:a=1"]
    command += ["-c:a", "aac", str(path)]
    subprocess.run(command, check=True, capture_output=True, timeout=60)
    return path


def _add(app, playback: Path, transcription_id: str = "onde") -> str:
    with session_scope(app.state.session_factory) as db:
        db.add(
            Transcription(
                id=transcription_id,
                title="Onde",
                status="completed",
                stage="completed",
                playback_path=str(playback),
            )
        )
    return transcription_id


def _work_dir(app, name: str = "onde") -> Path:
    directory = app.state.settings.media_dir / "transcriptions" / name
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def test_peaks_follow_the_sound_and_are_kept(app_client) -> None:
    client, app = app_client
    media = _synthetic(
        _work_dir(app) / "playback.m4a",
        "anullsrc=r=48000:cl=mono:d=1",
        "sine=frequency=440:sample_rate=48000:duration=1",
    )
    transcription_id = _add(app, media)

    response = client.get(f"/api/transcriptions/{transcription_id}/peaks")
    assert response.status_code == 200, response.text
    assert response.headers["x-peaks-per-second"] == "25"
    assert response.headers["content-type"] == "application/octet-stream"
    peaks = response.content
    assert 48 <= len(peaks) <= 54  # 2 s at 25 peaks per second, give or take the AAC padding
    assert max(peaks) == 255
    assert max(peaks[:20]) < 10  # the silence
    assert min(peaks[30:48]) > 200  # the sine, at constant loudness
    # No file path is given away.
    assert str(app.state.settings.media_dir) not in response.text

    cached = media.parent / "peaks.u8"
    assert cached.read_bytes() == peaks
    cached.write_bytes(b"\x07")
    assert client.get(f"/api/transcriptions/{transcription_id}/peaks").content == b"\x07"


def test_peaks_refused_without_sound_or_outside_media(app_client, tmp_path: Path) -> None:
    client, app = app_client
    assert client.get("/api/transcriptions/inconnue/peaks").status_code == 404

    outside = _synthetic(tmp_path / "ailleurs.m4a", "sine=frequency=440:duration=1")
    _add(app, outside, "dehors")
    response = client.get("/api/transcriptions/dehors/peaks")
    assert response.status_code == 404
    assert "ailleurs" not in response.text

    silent_video = _work_dir(app, "muette") / "playback.mp4"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-f", "lavfi", "-i",
         "testsrc2=size=160x90:rate=5:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         str(silent_video)],
        check=True, capture_output=True, timeout=60,
    )
    _add(app, silent_video, "muette")
    response = client.get("/api/transcriptions/muette/peaks")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_audio"
    assert not list(silent_video.parent.glob("peaks*"))
