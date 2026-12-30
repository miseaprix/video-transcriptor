from __future__ import annotations

import threading
from pathlib import Path

from fastapi.testclient import TestClient


def test_health_and_config(app_client) -> None:
    client, _app = app_client
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["database"] == "ok"

    whisper = client.get("/health/whisper")
    assert whisper.status_code == 200
    payload = whisper.json()
    assert "engine" in payload
    assert "model_cached" in payload
    assert len(payload["candidates"]) >= 3

    config = client.get("/api/config")
    assert config.status_code == 200
    body = config.json()
    assert body["app_name"]
    assert body["local_only"] is True
    assert body["accepted_formats"] == ["MP4", "MKV", "WEBM", "MOV", "AVI"]
    assert body["limits"]["max_file_size_mb"] > 0


def test_upload_pipeline_exports_websocket_and_delete(
    app_client, sample_video: Path, poll_completion
) -> None:
    client, app = app_client
    with sample_video.open("rb") as handle:
        response = client.post(
            "/api/transcriptions/upload",
            files={"file": (sample_video.name, handle, "video/mp4")},
        )
    assert response.status_code == 202, response.text
    created = response.json()
    transcription_id = created["id"]
    assert created["source"] == "upload"
    assert created["status"] in {"queued", "processing"}

    detail = poll_completion(client, transcription_id)
    assert detail["status"] == "completed", detail.get("error_message")
    assert detail["language_code"] == "fr"
    assert detail["segment_count"] == 2
    assert len(detail["segments"]) == 2
    assert "décisions" in detail["transcript_text"]
    assert detail["duration_seconds"] == 3.0
    assert detail["width"] == 640
    assert detail["height"] == 360
    assert detail["thumbnail_url"]
    assert detail["media_url"]
    assert any(event["stage"] == "saving" for event in detail["stage_events"])
    assert any(event["stage"] == "completed" for event in detail["stage_events"])
    assert all(event["at"] for event in detail["stage_events"])

    thumbnail = client.get(detail["thumbnail_url"])
    assert thumbnail.status_code == 200
    assert thumbnail.headers["content-type"] == "image/jpeg"

    media = client.get(detail["media_url"])
    assert media.status_code == 200
    assert media.headers["content-type"].startswith("video/mp4")

    partial = client.get(detail["media_url"], headers={"Range": "bytes=0-1023"})
    assert partial.status_code == 206
    assert partial.headers["content-range"].startswith("bytes 0-1023/")
    assert len(partial.content) == 1024

    txt = client.get(detail["txt_url"])
    assert txt.status_code == 200
    assert "Bonjour à toutes" in txt.text
    assert "attachment" in txt.headers["content-disposition"]

    srt = client.get(detail["srt_url"])
    assert srt.status_code == 200
    assert "00:00:00,000 --> 00:00:01,400" in srt.text
    assert "Bonjour à toutes et à tous." in srt.text

    download = client.get(detail["download_url"])
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]

    with client.websocket_connect(f"/ws/transcriptions/{transcription_id}") as websocket:
        message = websocket.receive_json()
    assert message["type"] == "progress"
    assert message["transcription"]["id"] == transcription_id

    listing = client.get("/api/transcriptions")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == transcription_id

    search = client.get("/api/transcriptions", params={"q": "décisions"})
    assert search.json()["total"] == 1
    missing = client.get("/api/transcriptions", params={"q": "introuvable"})
    assert missing.json()["total"] == 0

    folder = app.state.settings.media_dir / "transcriptions" / transcription_id
    assert folder.is_dir()
    deleted = client.delete(f"/api/transcriptions/{transcription_id}")
    assert deleted.status_code == 200
    assert not folder.exists()
    assert client.get(f"/api/transcriptions/{transcription_id}").status_code == 404


def test_duplicate_upload_returns_existing_id(
    app_client, sample_video: Path, poll_completion
) -> None:
    client, _app = app_client
    with sample_video.open("rb") as handle:
        first = client.post(
            "/api/transcriptions/upload",
            files={"file": (sample_video.name, handle, "video/mp4")},
        )
    assert first.status_code == 202
    poll_completion(client, first.json()["id"])

    with sample_video.open("rb") as handle:
        duplicate = client.post(
            "/api/transcriptions/upload",
            files={"file": ("autre-nom.mp4", handle, "video/mp4")},
        )
    assert duplicate.status_code == 409
    payload = duplicate.json()["error"]
    assert payload["code"] == "duplicate"
    assert payload["details"]["existing_id"] == first.json()["id"]


def test_unsupported_extension_is_rejected(app_client) -> None:
    client, _app = app_client
    response = client.post(
        "/api/transcriptions/upload",
        files={"file": ("notes.txt", b"pas une video", "text/plain")},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_format"


def test_corrupted_video_fails_cleanly(app_client, poll_completion) -> None:
    client, _app = app_client
    response = client.post(
        "/api/transcriptions/upload",
        files={"file": ("corrompu.mp4", b"not really an mp4" * 100, "video/mp4")},
    )
    assert response.status_code == 202
    detail = poll_completion(client, response.json()["id"])
    assert detail["status"] == "failed"
    assert detail["error_message"]
    assert "corrompu" in detail["error_message"].lower() or "lisible" in detail["error_message"].lower()
    assert client.get("/health").status_code == 200


def test_upload_size_limit_rejects_oversized_file(tmp_path: Path) -> None:
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        media_dir=tmp_path / "media",
        database_url=f"sqlite:///{tmp_path / 'limit.db'}",
        max_file_size_mb=1,
        log_json=False,
        log_level="WARNING",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        payload = b"x" * (1_400_000)
        response = client.post(
            "/api/transcriptions/upload",
            files={"file": ("gros.mp4", payload, "video/mp4")},
        )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"


def test_youtube_url_validation(app_client) -> None:
    client, _app = app_client
    for url, expected in [
        ("https://example.com/watch?v=jNQXAC9IVRw", "host_not_allowed"),
        ("ftp://youtube.com/watch?v=jNQXAC9IVRw", "invalid_url"),
        ("https://www.youtube.com/watch?v=short", "invalid_video_id"),
        ("https://www.youtube.com/playlist?list=PL1234567890", "invalid_video_id"),
        ("https://youtu.be/", "invalid_video_id"),
    ]:
        response = client.post("/api/transcriptions/youtube", json={"url": url})
        assert response.status_code == 422, (url, response.text)
        assert response.json()["error"]["code"] == expected, (url, response.text)


def test_missing_transcription_returns_404(app_client) -> None:
    client, _app = app_client
    response = client.get("/api/transcriptions/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_websocket_receives_real_pipeline_events(
    app_client, sample_video: Path, poll_completion
) -> None:
    client, app = app_client
    release = threading.Event()

    from app.services.engines import SegmentResult, TranscriptionResult

    def slow_transcribe(_audio_path, **_options):
        release.wait(timeout=10)
        return TranscriptionResult(
            segments=[SegmentResult(start=0.0, end=2.0, text="Événement temps réel.")],
            language="fr",
            language_probability=0.9,
        )

    app.state.engine.transcribe = slow_transcribe
    try:
        with sample_video.open("rb") as handle:
            response = client.post(
                "/api/transcriptions/upload",
                files={"file": ("websocket.mp4", handle, "video/mp4")},
            )
        assert response.status_code == 202
        transcription_id = response.json()["id"]

        with client.websocket_connect(f"/ws/transcriptions/{transcription_id}") as websocket:
            initial = websocket.receive_json()
            assert initial["type"] == "progress"
            release.set()
            message = websocket.receive_json()
            assert message["type"] in {"progress", "completed"}

        detail = poll_completion(client, transcription_id)
        assert detail["status"] == "completed"
    finally:
        release.set()
