"""Refused imports, durations, heartbeat and rotating log file."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.logging_config import configure_logging
from app.main import create_app
from app.services.engines import EngineError, SegmentResult, TranscriptionResult

SECRET_TEXT = "phrase strictement confidentielle"


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _wait_for(path: Path, message: str, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        for record in _records(path):
            if record["message"] == message:
                return record
        time.sleep(0.05)
    raise AssertionError(f"Absent des logs : {message}")


@pytest.fixture()
def logged_client(tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        database_url="",
        media_dir="",
        max_file_size_mb=1,
        log_file="logs/app.log",
        transcription_heartbeat_seconds=0.05,
    )
    with TestClient(create_app(settings)) as client:

        def transcribe(_audio: Path, *, on_position=None, **_options) -> TranscriptionResult:
            time.sleep(0.12)
            on_position(1.5)
            time.sleep(0.12)
            return TranscriptionResult(
                segments=[SegmentResult(start=0.0, end=1.0, text=SECRET_TEXT)], language="fr"
            )

        client.app.state.engine.transcribe = transcribe
        yield client, tmp_path / "logs" / "app.log"
    configure_logging("WARNING", False)


def _upload(client: TestClient, name: str, content: bytes, **headers: str):
    return client.post(
        "/api/transcriptions/upload", files={"file": (name, content, "video/mp4")}, headers=headers
    )


def test_refused_imports_are_logged(logged_client, sample_video: Path) -> None:
    client, log_path = logged_client
    youtube = "/api/transcriptions/youtube"
    assert _upload(client, "ok.mp4", sample_video.read_bytes()).status_code == 202
    responses = [
        _upload(client, "bis.mp4", sample_video.read_bytes()),
        _upload(client, "notes.txt", b"x"),
        _upload(client, "gros.mp4", b"x" * 1_400_000),
        _upload(client, "enorme.mp4", b"x" * 10_000_000),
        client.post(youtube, json={"url": "https://user:motdepasse@youtube.com/watch?v=abc"}),
        client.post(youtube, json={"url": "prive"}),
    ]
    refused = [item for item in _records(log_path) if item["message"] == "Import refusé"]
    assert [(item["code"], item["status"]) for item in refused] == [
        ("duplicate", 409),
        ("unsupported_format", 422),
        ("file_too_large", 413),
        ("file_too_large", 413),
        ("invalid_url", 422),
        ("validation_error", 422),
    ]
    assert [item["request_id"] for item in refused] == [
        response.headers["X-Request-ID"] for response in responses
    ]
    content = log_path.read_text(encoding="utf-8")
    assert "motdepasse" not in content
    assert "prive" not in content


def test_request_id_header_is_kept_only_when_safe(logged_client) -> None:
    client, _ = logged_client
    good = _upload(client, "a.txt", b"x", **{"X-Request-ID": "proxy-42"})
    assert good.headers["X-Request-ID"] == "proxy-42"
    bad = _upload(client, "a.txt", b"x", **{"X-Request-ID": "x" * 500})
    assert len(bad.headers["X-Request-ID"]) == 12


def test_http_log_keeps_writes_and_skips_polling(logged_client) -> None:
    client, log_path = logged_client
    created = _upload(client, "corrompu.mp4", b"pas une video" * 9).json()
    _wait_for(log_path, "Job en échec")
    client.get(f"/api/transcriptions/{created['id']}")
    client.delete(f"/api/transcriptions/{created['id']}")
    client.get(f"/api/transcriptions/{created['id']}")
    http = [
        (item["method"], item["status"])
        for item in _records(log_path)
        if item["message"] == "Requête HTTP"
    ]
    assert http == [("POST", 202), ("DELETE", 200), ("GET", 404)]


def test_durations_and_heartbeat(logged_client, sample_video: Path) -> None:
    client, log_path = logged_client
    _upload(client, "ok.mp4", sample_video.read_bytes())
    done = _wait_for(log_path, "Job terminé")
    stages = done["stage_seconds"]
    assert set(stages) == {"verifying", "preparing_audio", "transcribing", "saving"}
    assert stages["transcribing"] >= 0.2
    assert done["total_seconds"] >= sum(stages.values()) - 0.1

    finished = [item for item in _records(log_path) if item["message"] == "Étape terminée"]
    assert {item["stage"]: item["duration_seconds"] for item in finished} == stages

    beats = [item for item in _records(log_path) if item["message"] == "Transcription en cours"]
    assert "audio_percent" not in beats[0], "aucun pourcentage sans position réelle"
    assert beats[-1]["audio_position_seconds"] == 1.5
    assert beats[-1]["audio_percent"] == 50.0
    assert SECRET_TEXT not in log_path.read_text(encoding="utf-8")


def test_failed_job_logs_code_stage_and_duration(logged_client, sample_video: Path) -> None:
    client, log_path = logged_client

    def broken(_audio: Path, **_options) -> TranscriptionResult:
        raise EngineError("Panne du moteur")

    client.app.state.engine.transcribe = broken
    _upload(client, "ok.mp4", sample_video.read_bytes())
    failed = _wait_for(log_path, "Job en échec")
    assert (failed["code"], failed["stage"]) == ("transcription_failed", "transcribing")
    assert failed["total_seconds"] > 0
    assert "transcribing" in failed["stage_seconds"]


def test_file_rotation_keeps_stdout(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "app.log"
    try:
        configure_logging("INFO", True, log_file=path, max_bytes=500, backup_count=2)
        for index in range(30):
            logging.getLogger("test").info("ligne %d", index)
    finally:
        configure_logging("WARNING", False)
    assert sorted(item.name for item in tmp_path.iterdir()) == ["app.log", "app.log.1", "app.log.2"]
    assert len(capsys.readouterr().out.splitlines()) == 30


def test_unusable_log_file_does_not_block_startup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "fichier").write_text("x")
    try:
        configure_logging("INFO", True, log_file=tmp_path / "fichier" / "app.log")
        logging.getLogger("test").info("toujours là")
    finally:
        configure_logging("WARNING", False)
    assert "toujours là" in capsys.readouterr().out


def test_log_file_is_optional() -> None:
    assert Settings(_env_file=None, log_file="").log_file is None
