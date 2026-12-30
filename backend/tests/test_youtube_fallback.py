"""YouTube refusing the video stream: the sound alone, once. yt-dlp is always simulated."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import app.services.pipeline as pipeline_module
import app.services.youtube as youtube
from app.config import Settings
from app.errors import YouTubeError
from app.services.pipeline import AUDIO_ONLY_NOTICE
from app.services.youtube import YouTubeDownload, YouTubeVideo

URL = "https://www.youtube.com/watch?v=C8MHCNtxITg"
VIDEO = YouTubeVideo("C8MHCNtxITg", URL, "Une vidéo", 60.0, URL)
AUDIO_FORMAT = "ba[ext=m4a]/ba"
BOT = "ERROR: [youtube] C8MHCNtxITg: Sign in to confirm you’re not a bot."
FORBIDDEN = "ERROR: unable to download video data: HTTP Error 403: Forbidden"


@pytest.fixture()
def ytdlp(monkeypatch):
    """Fake yt-dlp: `errors` maps "video"/"audio" to the stderr of a failed run."""
    state: dict = {"commands": [], "errors": {}}

    def run(command, **_kwargs):
        state["commands"].append(command)
        kind = "audio" if command[command.index("--format") + 1] == AUDIO_FORMAT else "video"
        if kind in state["errors"]:
            return subprocess.CompletedProcess(command, 1, "", state["errors"][kind])
        template = Path(command[command.index("--output") + 1])
        target = template.with_name("source.m4a" if kind == "audio" else "source.mp4")
        target.write_bytes(b"x" * 10)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(youtube.subprocess, "run", run)
    return state


def _settings(tmp_path: Path, **values) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path, **values)


def test_video_is_kept_when_youtube_allows_it(tmp_path, ytdlp) -> None:
    result = youtube.download_video(VIDEO, tmp_path, _settings(tmp_path))
    assert result.path.name == "source.mp4" and result.audio_only_reason is None
    assert len(ytdlp["commands"]) == 1


@pytest.mark.parametrize(
    ("stderr", "reason"),
    [
        (BOT, "vérification anti-robot"),
        (FORBIDDEN, "accès refusé (HTTP 403)"),
        ("ERROR: [youtube] x: Requested format is not available.", "format vidéo indisponible"),
    ],
)
def test_refused_video_falls_back_to_sound_once(tmp_path, ytdlp, stderr, reason) -> None:
    ytdlp["errors"]["video"] = stderr
    (tmp_path / "source.f616.mp4").write_bytes(b"partiel")  # left by the refused attempt
    result = youtube.download_video(VIDEO, tmp_path, _settings(tmp_path))
    assert result.path.name == "source.m4a"
    assert result.audio_only_reason == reason
    assert [path.name for path in tmp_path.glob("source.*")] == ["source.m4a"]
    video_command, audio_command = ytdlp["commands"]
    assert "--merge-output-format" not in audio_command


def test_other_failures_do_not_fall_back(tmp_path, ytdlp) -> None:
    ytdlp["errors"]["video"] = "ERROR: [youtube] x: Private video. Sign in if you've been granted access"
    with pytest.raises(YouTubeError, match="privée"):
        youtube.download_video(VIDEO, tmp_path, _settings(tmp_path))
    assert len(ytdlp["commands"]) == 1


def test_refused_sound_fails_without_new_attempts(tmp_path, ytdlp) -> None:
    ytdlp["errors"] = {"video": BOT, "audio": BOT}
    with pytest.raises(YouTubeError) as error:
        youtube.download_video(VIDEO, tmp_path, _settings(tmp_path))
    assert error.value.code == "youtube_unavailable"
    assert len(ytdlp["commands"]) == 2


def test_transcription_completes_from_the_sound(app_client, sample_video, poll_completion, monkeypatch):
    client, _app = app_client

    def download(video, destination: Path, _settings):
        target = destination / "source.m4a"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-i", str(sample_video), "-vn", "-c:a", "copy", str(target)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return YouTubeDownload(target, video, audio_only_reason="vérification anti-robot")

    monkeypatch.setattr(pipeline_module, "fetch_video_metadata", lambda *_args: VIDEO)
    monkeypatch.setattr(pipeline_module, "download_video", download)
    response = client.post("/api/transcriptions/youtube", json={"url": URL})
    assert response.status_code == 202, response.text

    transcription_id = response.json()["id"]
    done = poll_completion(client, transcription_id)
    assert done["status"] == "completed", done["error_message"]
    assert done["has_video"] is False and done["thumbnail_url"] is None
    assert f"{AUDIO_ONLY_NOTICE} (vérification anti-robot)" in [
        event["message"] for event in done["stage_events"] if event["stage"] == "receiving"
    ]
    [attempt] = client.get(f"/api/transcriptions/{transcription_id}/history").json()
    assert attempt["status"] == "completed"
    assert attempt["stages"][0]["stage"] == "receiving"
    assert attempt["stages"][0]["message"] == f"{AUDIO_ONLY_NOTICE} (vérification anti-robot)"
    media = client.get(done["media_url"])
    assert media.status_code == 200 and media.headers["content-type"].startswith("audio/")
