"""History of a transcription: attempts recorded by the pipeline, rebuilt for older data."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from app.database import session_scope
from app.models import Transcription, TranscriptionEvent
from app.services import history
from fake_model import Reply
from test_retry import URL, _failing_engine, _retry, _upload, calls  # noqa: F401

CREATED = datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc)


def _history(client, transcription_id: str) -> list[dict]:
    response = client.get(f"/api/transcriptions/{transcription_id}/history")
    assert response.status_code == 200, response.text
    return response.json()


def test_failed_then_relaunched_attempts(app_client, calls, poll_completion):  # noqa: F811
    client, app = app_client
    working = _failing_engine(app)
    transcription_id = client.post("/api/transcriptions/youtube", json={"url": URL}).json()["id"]
    assert poll_completion(client, transcription_id)["status"] == "failed"
    app.state.engine.transcribe = working
    _retry(client, transcription_id)
    assert poll_completion(client, transcription_id)["status"] == "completed"

    second, first = _history(client, transcription_id)
    assert (first["number"], first["trigger"], first["status"]) == (1, "created", "failed")
    assert first["stage"] == "transcribing"
    assert first["error_message"] == "Le moteur a planté."
    assert first["error_code"] == "transcription_failed"
    assert [s["stage"] for s in first["stages"]] == [
        "receiving", "verifying", "preparing_audio", "transcribing"
    ]  # fmt: skip
    assert first["stages"][-1]["status"] == "failed"
    assert all(s["seconds"] is not None for s in first["stages"])
    assert first["files"] == {"video": "made", "playback": "source", "audio": "made"}
    assert first["engine"] and first["model"]

    assert (second["number"], second["trigger"], second["status"]) == (2, "retry", "completed")
    assert second["files"] == {"video": "reused", "playback": "reused", "audio": "reused"}
    assert [s["stage"] for s in second["stages"]] == [
        "verifying", "preparing_audio", "transcribing", "saving"
    ]  # fmt: skip
    assert second["error_message"] is None and second["seconds"] is not None
    assert client.get("/api/transcriptions/inconnue/history").status_code == 404


def test_restart_interrupts_the_running_attempt(app_client, sample_video, poll_completion):
    client, app = app_client
    transcription_id = _upload(client, sample_video)
    assert poll_completion(client, transcription_id)["status"] == "completed"
    with session_scope(app.state.session_factory) as db:
        db.get(Transcription, transcription_id).status = "processing"
        attempt = db.query(TranscriptionEvent).one()
        attempt.status, attempt.finished_at = "running", None
        attempt.details = {**attempt.details, "stages": [
            {"stage": "transcribing", "status": "running", "started_at": "2026-12-25T16:00:00Z"}
        ]}  # fmt: skip

    app.state.runner.recover_pending()
    assert poll_completion(client, transcription_id)["status"] == "completed"
    second, first = _history(client, transcription_id)
    assert first["status"] == "interrupted"
    assert first["stages"][0]["status"] == "interrupted"
    assert "redémarré" in first["error_message"]
    assert (second["trigger"], second["status"]) == ("restart", "completed")


def test_reconstruct_from_stage_events() -> None:
    def event(stage, status, minute, message=None):
        return {"stage": stage, "status": status, "at": f"2026-12-25T16:{minute:02d}:00Z", "message": message}

    events = [
        event("receiving", "running", 0),
        event("receiving", "failed", 1, "YouTube demande une vérification anti-robot."),
        event("failed", "failed", 1, "YouTube demande une vérification anti-robot."),
        event("queued", "info", 10, "Relance demandée."),
        event("receiving", "running", 10),
        event("receiving", "done", 12),
        event("transcribing", "running", 13, "faster-whisper · large-v3"),
        event("queued", "info", 20, "Reprise après redémarrage du service."),
        event("transcribing", "running", 21, "faster-whisper · large-v3"),
        event("transcribing", "done", 25),
        event("completed", "done", 26),
        "illisible",
    ]
    first, second, third = history.reconstruct(events, CREATED, active=False)
    assert first["status"] == "failed" and first["stage"] == "receiving"
    assert first["error_message"] == "YouTube demande une vérification anti-robot."
    assert first["details"]["stages"][0]["status"] == "failed"
    assert (second["trigger"], second["status"], second["stage"]) == ("retry", "interrupted", "transcribing")
    assert second["details"]["model"] == "large-v3"
    assert second["details"]["stages"][-1]["status"] == "interrupted"
    assert (third["trigger"], third["status"]) == ("restart", "completed")
    assert third["finished_at"] == datetime(2026, 12, 25, 16, 26, tzinfo=timezone.utc)

    (only,) = history.reconstruct([], CREATED, active=True)
    assert only["status"] == "running" and only["finished_at"] is None


def test_backfill_is_idempotent(app_client):
    client, app = app_client
    with session_scope(app.state.session_factory) as db:
        db.add(
            Transcription(
                id="ancienne",
                title="Ancienne",
                status="failed",
                stage="failed",
                created_at=CREATED,
                stage_events=[
                    {"stage": "verifying", "status": "running", "at": "2026-12-25T16:00:00Z"},
                    {"stage": "verifying", "status": "failed", "at": "2026-12-25T16:00:30Z", "message": "Fichier illisible."},
                ],
            )
        )
    assert history.backfill(app.state.session_factory) == 1
    assert history.backfill(app.state.session_factory) == 0
    (entry,) = _history(client, "ancienne")
    assert entry["reconstructed"] and entry["status"] == "failed"
    assert entry["stages"][0]["seconds"] == 30.0
    assert entry["error_message"] == "Fichier illisible."


def test_summary_generations_are_recorded(ai):
    ai.server.reply = lambda _call: Reply(json.dumps({"context": "Réunion.", "key_points": [], "topics": [], "people": []}))
    assert ai.post("/summary").status_code == 202
    assert ai.job("summary")["status"] == "completed"
    (entry,) = _history(ai.client, ai.id)
    assert (entry["kind"], entry["number"], entry["status"]) == ("summary", 1, "completed")
    assert entry["model"] == "petit:latest"
