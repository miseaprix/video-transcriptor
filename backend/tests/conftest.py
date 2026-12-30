from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import session_scope
from app.main import create_app
from app.models import Segment, Transcription
from app.services.engines import SegmentResult, TranscriptionResult

from fake_model import FakeModelServer


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("samples") / "reunion-test.mp4"
    command = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=640x360:rate=25:duration=3",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=3",
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(target),
    ]
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    return target


@pytest.fixture()
def app_client(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        media_dir=tmp_path / "media",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        log_json=False,
        log_level="WARNING",
        whisper_engine="auto",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        def fake_transcribe(_audio_path: Path, **_options) -> TranscriptionResult:
            return TranscriptionResult(
                segments=[
                    SegmentResult(
                        start=0.0,
                        end=1.4,
                        text="Bonjour à toutes et à tous.",
                        words=[
                            {"word": "Bonjour", "start": 0.0, "end": 0.4, "probability": 0.99}
                        ],
                    ),
                    SegmentResult(
                        start=1.4,
                        end=2.8,
                        text="Nous validons les décisions du projet.",
                    ),
                ],
                language="fr",
                language_probability=0.98,
            )

        app.state.engine.transcribe = fake_transcribe
        yield client, app


@pytest.fixture()
def poll_completion():
    import time

    def poll(client: TestClient, transcription_id: str, timeout: float = 60.0) -> dict:
        deadline = time.time() + timeout
        last: dict = {}
        while time.time() < deadline:
            response = client.get(f"/api/transcriptions/{transcription_id}")
            assert response.status_code == 200, response.text
            last = response.json()
            if last["status"] in {"completed", "failed"}:
                return last
            time.sleep(0.2)
        raise AssertionError(f"Le job n'est pas terminé : {last}")

    return poll


@pytest.fixture()
def model_server():
    server = FakeModelServer()
    yield server
    server.close()


LONG_WORDS = "nous parlons du budget et du calendrier de la prochaine livraison avec toute l'équipe"


@pytest.fixture()
def ai(app_client, model_server):
    """A transcription ready for the AI features, connected to the fake model server."""
    client, app = app_client
    return AiBench(client, app, model_server)


class AiBench:
    def __init__(self, client: TestClient, app, server: FakeModelServer) -> None:
        self.client = client
        self.app = app
        self.server = server
        self.configure()
        self.id = self.add(["Bonjour, ici Sophie Martin.", "Karim enverra le devis vendredi."])

    def configure(self, **values: object) -> None:
        """Create the profile of the bench, or change it."""
        body = {"name": "Banc", "base_url": self.server.url, "model": "petit:latest", **values}
        active = self.client.get("/api/ai/settings").json()["active"]
        if active:
            response = self.client.put(f"/api/ai/profiles/{active}", json=body)
        else:
            response = self.client.post("/api/ai/profiles", json=body)
        assert response.status_code in {200, 201}, response.text

    def add(self, texts: list[str], transcription_id: str = "reunion") -> str:
        with session_scope(self.app.state.session_factory) as db:
            db.add(
                Transcription(
                    id=transcription_id,
                    title="Réunion",
                    status="completed",
                    stage="completed",
                    segment_count=len(texts),
                    transcript_text=" ".join(texts),
                    segments=[
                        Segment(index=i, start_seconds=i * 5.0, end_seconds=i * 5.0 + 4, text=text)
                        for i, text in enumerate(texts)
                    ],
                )
            )
        return transcription_id

    def add_long(self, lines: int = 400) -> str:
        return self.add([f"Phrase {i} : {LONG_WORDS}." for i in range(lines)], "longue")

    def url(self, path: str = "", transcription_id: str | None = None) -> str:
        return f"/api/transcriptions/{transcription_id or self.id}/ai{path}"

    def post(self, path: str, body: dict | None = None, transcription_id: str | None = None):
        return self.client.post(self.url(path, transcription_id), json=body or {})

    def state(self, transcription_id: str | None = None) -> dict:
        return self.client.get(self.url("", transcription_id)).json()

    def wait(self, check, timeout: float = 60.0):
        """Poll until `check` returns something true."""
        import time

        deadline = time.time() + timeout
        while time.time() < deadline:
            if found := check():
                return found
            time.sleep(0.02)
        raise AssertionError("Délai dépassé")

    def job(self, kind: str, transcription_id: str | None = None) -> dict:
        """The job of this kind once it is finished."""

        def finished():
            job = self.state(transcription_id)["jobs"].get(kind)
            return job if job and job["status"] not in {"queued", "running"} else None

        return self.wait(finished)
