"""Relaunch of a failed transcription: refusal, YouTube, reuse of finished files, partial files."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

import app.services.pipeline as pipeline_module
from app.database import session_scope
from app.models import Transcription
from app.services.engines import EngineError
from app.services.youtube import YouTubeDownload, YouTubeVideo
from app.errors import YouTubeError

URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


@pytest.fixture()
def calls(monkeypatch, sample_video: Path) -> dict[str, list]:
    """Count downloads, conversions and extractions; YouTube is faked with the sample video."""
    counted: dict[str, list] = {"download": [], "playback": [], "audio": [], "download_fails": []}

    def metadata(url, _settings):
        return YouTubeVideo("jNQXAC9IVRw", URL, "Me at the zoo", 3.0, URL)

    def download(video, destination: Path, _settings):
        counted["download"].append(sorted(path.name for path in destination.glob("source.*")))
        if counted["download_fails"]:
            raise YouTubeError(counted["download_fails"].pop(), code="youtube_unavailable")
        target = destination / "source.mp4"
        shutil.copyfile(sample_video, target)
        return YouTubeDownload(path=target, video=video)

    def counting(name, original):
        def wrapper(*args, **kwargs):
            counted[name].append(args)
            return original(*args, **kwargs)

        return wrapper

    monkeypatch.setattr(pipeline_module, "fetch_video_metadata", metadata)
    monkeypatch.setattr(pipeline_module, "download_video", download)
    monkeypatch.setattr(
        pipeline_module, "prepare_playback", counting("playback", pipeline_module.prepare_playback)
    )
    monkeypatch.setattr(
        pipeline_module, "extract_audio", counting("audio", pipeline_module.extract_audio)
    )
    return counted


def _failing_engine(app):
    working = app.state.engine.transcribe

    def broken(*_args, **_kwargs):
        raise EngineError("Le moteur a planté.")

    app.state.engine.transcribe = broken
    return working


def _upload(client, sample_video: Path) -> str:
    with sample_video.open("rb") as handle:
        response = client.post(
            "/api/transcriptions/upload", files={"file": (sample_video.name, handle, "video/mp4")}
        )
    assert response.status_code == 202, response.text
    return response.json()["id"]


def _wait_released(client, transcription_id: str) -> None:
    """The final status is written before the runner lets the job go: on a loaded machine, a retry
    sent in between is refused with job_running."""
    deadline = time.monotonic() + 60
    while client.app.state.runner.is_running(transcription_id) and time.monotonic() < deadline:
        time.sleep(0.05)


def _retry(client, transcription_id: str) -> dict:
    _wait_released(client, transcription_id)
    response = client.post(f"/api/transcriptions/{transcription_id}/retry")
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "queued" and body["error_message"] is None
    return body


def test_retry_is_refused_unless_failed(app_client, sample_video, poll_completion, monkeypatch):
    client, app = app_client
    transcription_id = _upload(client, sample_video)
    assert poll_completion(client, transcription_id)["status"] == "completed"
    _wait_released(client, transcription_id)

    response = client.post(f"/api/transcriptions/{transcription_id}/retry")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_failed"
    assert client.post("/api/transcriptions/inconnue/retry").status_code == 404

    with session_scope(app.state.session_factory) as db:
        db.get(Transcription, transcription_id).status = "failed"
    monkeypatch.setattr(app.state.runner, "is_running", lambda _id: True)
    response = client.post(f"/api/transcriptions/{transcription_id}/retry")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_running"


def test_youtube_download_failure_downloads_again(app_client, calls, poll_completion):
    client, _app = app_client
    calls["download_fails"].append("Vidéo momentanément indisponible.")
    response = client.post("/api/transcriptions/youtube", json={"url": URL})
    assert response.status_code == 202, response.text
    transcription_id = response.json()["id"]

    failed = poll_completion(client, transcription_id)
    assert failed["status"] == "failed"
    assert failed["error_message"] == "Vidéo momentanément indisponible."
    # What an interrupted yt-dlp leaves behind: never resumed.
    work_dir = Path(client.app.state.settings.media_dir) / "transcriptions" / transcription_id
    (work_dir / "source.mp4.part").write_bytes(b"\0" * 100)

    _retry(client, transcription_id)
    done = poll_completion(client, transcription_id)
    assert done["status"] == "completed", done["error_message"]
    assert done["id"] == transcription_id
    assert done["title"] == "Me at the zoo"
    assert done["source_url"] == URL
    assert done["error_message"] is None
    assert calls["download"] == [[], []]
    events = done["stage_events"]
    assert {"stage": "receiving", "status": "failed"}.items() <= next(
        event for event in events if event["status"] == "failed"
    ).items()
    assert any(event["message"] == "Relance demandée." for event in events)


def test_failure_after_download_reuses_files(app_client, calls, poll_completion):
    client, app = app_client
    working = _failing_engine(app)
    transcription_id = client.post("/api/transcriptions/youtube", json={"url": URL}).json()["id"]
    failed = poll_completion(client, transcription_id)
    assert failed["status"] == "failed"
    assert failed["error_message"] == "Le moteur a planté."
    with session_scope(app.state.session_factory) as db:
        audio = db.get(Transcription, transcription_id).audio_path
    assert audio and Path(audio).is_file()

    app.state.engine.transcribe = working
    _retry(client, transcription_id)
    done = poll_completion(client, transcription_id)
    assert done["status"] == "completed", done["error_message"]
    assert len(calls["download"]) == 1
    assert len(calls["playback"]) == 1
    assert len(calls["audio"]) == 1
    assert not Path(audio).exists()


def test_partial_files_are_never_reused(app_client, calls, sample_video, poll_completion):
    client, app = app_client
    working = _failing_engine(app)
    transcription_id = _upload(client, sample_video)
    assert poll_completion(client, transcription_id)["status"] == "failed"

    with session_scope(app.state.session_factory) as db:
        record = db.get(Transcription, transcription_id)
        audio = Path(record.audio_path)
        empty = audio.parent / "playback.mp4"
        empty.write_bytes(b"")
        record.playback_path = str(empty)
    audio.write_bytes(audio.read_bytes()[: audio.stat().st_size // 2])

    app.state.engine.transcribe = working
    _retry(client, transcription_id)
    done = poll_completion(client, transcription_id)
    assert done["status"] == "completed", done["error_message"]
    assert len(calls["playback"]) == 2
    assert len(calls["audio"]) == 2
    with session_scope(app.state.session_factory) as db:
        assert db.get(Transcription, transcription_id).playback_path != str(empty)


def test_upload_without_source_is_refused(app_client, sample_video, poll_completion):
    client, app = app_client
    _failing_engine(app)
    transcription_id = _upload(client, sample_video)
    assert poll_completion(client, transcription_id)["status"] == "failed"
    with session_scope(app.state.session_factory) as db:
        Path(db.get(Transcription, transcription_id).source_path).unlink()

    response = client.post(f"/api/transcriptions/{transcription_id}/retry")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "source_missing"
