"""Folders, and their copies in an Open WebUI knowledge base (a fake one)."""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import session_scope
from app.main import create_app
from app.models import (
    AiDocument,
    Segment,
    Transcription,
    TranscriptionFolder,
    TranscriptionVoices,
)
from app.services.ai import openwebui
from fake_openwebui import KEY, FakeOpenWebUI


@pytest.fixture()
def owui():
    server = FakeOpenWebUI()
    yield server
    server.close()


def make_app(tmp_path: Path) -> object:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        media_dir=tmp_path / "media",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        log_json=False,
        log_level="WARNING",
        knowledge_delay_seconds=0,
        knowledge_retry_seconds=0.05,
    )
    return create_app(settings)


class Bench:
    def __init__(self, client: TestClient, app, server: FakeOpenWebUI) -> None:
        self.client, self.app, self.server = client, app, server
        response = client.post(
            "/api/ai/profiles",
            json={
                "name": "Open WebUI",
                "provider": "openai",
                "base_url": f"{server.url}/api",
                "model": "llama3",
                "api_key": KEY,
            },
        )
        assert response.status_code == 201, response.text
        self.profile = response.json()["active"]

    def folder(self, name: str, base: str | None = None, model: str | None = None) -> str:
        folders = self.client.post("/api/folders", json={"name": name}).json()
        folder = next(item for item in folders if item["name"] == name)
        if base:
            response = self.client.put(
                f"/api/folders/{folder['id']}/knowledge",
                json={"profile_id": self.profile, "knowledge_id": base, "model": model},
            )
            assert response.status_code == 200, response.text
        return folder["id"]

    def add(self, transcription_id: str, title: str, texts: list[str]) -> str:
        with session_scope(self.app.state.session_factory) as db:
            db.add(
                Transcription(
                    id=transcription_id,
                    title=title,
                    status="completed",
                    stage="completed",
                    duration_seconds=125,
                    segment_count=len(texts),
                    transcript_text=" ".join(texts),
                    segments=[
                        Segment(index=i, start_seconds=i * 61.0, end_seconds=i * 61.0 + 4, text=t)
                        for i, t in enumerate(texts)
                    ],
                )
            )
        return transcription_id

    def move(self, transcription_id: str, folder_id: str | None) -> dict:
        response = self.client.put(
            f"/api/transcriptions/{transcription_id}/folder", json={"folder_id": folder_id}
        )
        assert response.status_code == 200, response.text
        return response.json()

    def state(self, transcription_id: str) -> dict | None:
        return self.client.get(f"/api/transcriptions/{transcription_id}/knowledge").json()[
            "knowledge"
        ]

    def wait(self, check, timeout: float = 60.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if found := check():
                return found
            time.sleep(0.02)
        raise AssertionError("Délai dépassé")

    def settled(self, transcription_id: str, status: str = "sent") -> dict | None:
        return self.wait(
            lambda: (found := self.state(transcription_id)) and found["status"] == status and found
        )


@pytest.fixture()
def bench(tmp_path: Path, owui: FakeOpenWebUI, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(openwebui, "POLL_SECONDS", 0.01)
    app = make_app(tmp_path)
    with TestClient(app) as client:
        yield Bench(client, app, owui)


def test_folders_are_created_renamed_filtered_and_deleted(bench: Bench) -> None:
    client = bench.client
    alpha = bench.folder("Alpha")
    assert client.post("/api/folders", json={"name": " alpha "}).status_code == 409
    assert client.post("/api/folders", json={"name": "  "}).status_code == 422
    bench.add("a", "Point Alpha", ["Bonjour."])
    bench.add("b", "Sans dossier", ["Bonjour."])
    bench.move("a", alpha)
    assert client.put("/api/transcriptions/a/folder", json={"folder_id": "nope"}).status_code == 404

    def listed(folder: str) -> list[str]:
        return [item["id"] for item in client.get(f"/api/transcriptions?folder={folder}").json()["items"]]

    assert listed(alpha) == ["a"]
    assert listed("none") == ["b"]
    assert client.get("/api/transcriptions/a").json()["folder_id"] == alpha
    folders = client.patch(f"/api/folders/{alpha}", json={"name": "Alpha 2027"}).json()
    assert folders[0]["name"] == "Alpha 2027" and folders[0]["count"] == 1
    # Without a link, nothing is ever sent.
    assert bench.state("a") is None and bench.server.files == {}
    assert client.delete(f"/api/folders/{alpha}").json() == []
    assert client.get("/api/transcriptions/a").json()["folder_id"] is None


def test_import_into_a_folder_sends_the_finished_transcription(
    bench: Bench, sample_video: Path
) -> None:
    def fake_transcribe(_audio, **_options):
        from app.services.engines import SegmentResult, TranscriptionResult

        return TranscriptionResult(
            segments=[SegmentResult(start=0.0, end=1.0, text="Le comité valide le budget.")],
            language="fr",
            language_probability=0.9,
        )

    bench.app.state.engine.transcribe = fake_transcribe
    alpha = bench.folder("Alpha", "kb-alpha")
    with sample_video.open("rb") as handle:
        response = bench.client.post(
            "/api/transcriptions/upload",
            files={"file": ("comite.mp4", handle, "video/mp4")},
            data={"folder_id": alpha},
        )
    assert response.status_code == 202, response.text
    created = response.json()
    assert created["folder_id"] == alpha
    bench.settled(created["id"])
    [document] = bench.server.documents("kb-alpha")
    assert document.startswith("# comite\n")
    assert "[00:00:00] Le comité valide le budget." in document
    assert bench.server.documents("kb-perso") == []
    file_name = next(iter(bench.server.files.values()))["name"]
    assert file_name.startswith("comite (") and file_name.endswith(").md")

    refused = bench.client.post(
        "/api/transcriptions/upload",
        files={"file": ("autre.mp4", b"x", "video/mp4")},
        data={"folder_id": "inconnu"},
    )
    assert refused.json()["error"]["code"] == "folder_not_found"


def test_a_new_version_replaces_the_previous_one(bench: Bench) -> None:
    alpha = bench.folder("Alpha", "kb-alpha")
    bench.add("a", "Comité", ["Karim enverra le devis.", "Sophie relit le contrat."])
    with session_scope(bench.app.state.session_factory) as db:
        db.add(TranscriptionVoices(transcription_id="a", names={"1": "Karim"}))
    bench.move("a", alpha)
    first = bench.settled("a")
    [document] = bench.server.documents("kb-alpha")
    assert "- Intervenants : Karim" in document
    assert "[00:01:01] Sophie relit le contrat." in document
    assert "## Compte-rendu" not in document

    with session_scope(bench.app.state.session_factory) as db:
        db.add(
            AiDocument(
                transcription_id="a",
                kind="summary",
                model="m",
                content={
                    "context": "Réunion de lancement.",
                    "key_points": [{"text": "Devis attendu.", "segment": 1}],
                    "topics": [{"title": "Contrat", "summary": "Relecture.", "segments": [2]}],
                },
            )
        )
    bench.app.state.ai_runner.content_changed("a")
    item = bench.client.post(
        "/api/transcriptions/a/ai/items",
        json={"kind": "action", "text": "Envoyer le devis", "owner": "Karim", "due": "vendredi"},
    )
    assert item.status_code == 201
    bench.wait(lambda: "Envoyer le devis" in "".join(bench.server.documents("kb-alpha")))
    second = bench.settled("a")
    [document] = bench.server.documents("kb-alpha")
    assert len(bench.server.files) == 1
    assert "## Compte-rendu\n\nRéunion de lancement." in document
    assert "- Devis attendu." in document and "### Contrat" in document
    assert "## Actions\n\n- Envoyer le devis — Responsable : Karim — Échéance : vendredi" in document
    assert document.index("## Actions") < document.index("## Transcription")
    assert second["sent_at"] >= first["sent_at"]


def test_moving_or_deleting_removes_the_copy_from_the_old_base(bench: Bench) -> None:
    alpha = bench.folder("Alpha", "kb-alpha")
    perso = bench.folder("Perso", "kb-perso")
    bench.add("a", "Comité Alpha", ["Budget."])
    bench.add("b", "Rendez-vous perso", ["Dentiste."])
    bench.move("a", alpha)
    bench.move("b", perso)
    bench.settled("a")
    bench.settled("b")
    # Never mixed.
    assert ["Comité Alpha" in text for text in bench.server.documents("kb-alpha")] == [True]
    assert ["Rendez-vous perso" in text for text in bench.server.documents("kb-perso")] == [True]

    bench.move("a", perso)
    bench.wait(lambda: not bench.server.documents("kb-alpha"))
    bench.settled("a")
    assert len(bench.server.documents("kb-perso")) == 2

    bench.move("a", None)
    # The copy leaves the base before the queue records it: wait for the record.
    bench.wait(lambda: bench.state("a") is None)
    assert len(bench.server.documents("kb-perso")) == 1

    assert bench.client.delete("/api/transcriptions/b").status_code == 200
    bench.wait(lambda: not bench.server.files)

    # Unlinking a folder takes its copies out of the base.
    bench.add("c", "Encore Alpha", ["Suite."])
    bench.move("c", alpha)
    bench.settled("c")
    bench.client.put(f"/api/folders/{alpha}/knowledge", json={"profile_id": None})
    bench.wait(lambda: not bench.server.files)


def test_a_move_during_a_removal_is_not_lost(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Moved back into a folder while its copy is being removed: a new copy is still sent."""
    alpha = bench.folder("Alpha", "kb-alpha")
    bench.add("a", "Comité", ["Budget."])
    bench.move("a", alpha)
    bench.settled("a")
    delete = openwebui.OpenWebUI.delete

    async def delete_then_move_back(self, file_id: str) -> None:
        await delete(self, file_id)
        monkeypatch.setattr(openwebui.OpenWebUI, "delete", delete)
        with session_scope(bench.app.state.session_factory) as db:
            db.get_one(Transcription, "a").folder_link = TranscriptionFolder(folder_id=alpha)
        bench.app.state.knowledge.openwebui.touch(["a"], now=True)

    monkeypatch.setattr(openwebui.OpenWebUI, "delete", delete_then_move_back)
    bench.move("a", None)
    bench.wait(lambda: len(bench.server.documents("kb-alpha")) == 1)
    assert bench.settled("a")["status"] == "sent"


def test_an_unreachable_server_is_tried_again(bench: Bench) -> None:
    alpha = bench.folder("Alpha", "kb-alpha")
    bench.add("a", "Comité", ["Budget."])
    bench.server.down = True
    bench.move("a", alpha)
    waiting = bench.wait(lambda: (found := bench.state("a")) and found["attempts"] >= 2 and found)
    assert waiting["status"] == "pending"
    assert "coupée" in waiting["error_message"]
    assert waiting["next_attempt_at"]
    bench.server.down = False
    bench.settled("a")
    assert len(bench.server.documents("kb-alpha")) == 1

    # A refusal is not tried again until asked.
    bench.server.status = 401
    bench.client.post("/api/transcriptions/a/knowledge/send", json={})
    failed = bench.settled("a", "failed")
    assert failed["attempts"] == 1 and "clé API" in failed["error_message"]
    bench.server.status = None
    bench.client.post("/api/transcriptions/a/knowledge/send", json={})
    bench.settled("a")
    # Replaced, not stacked.
    assert len(bench.server.files) == 1


def test_a_whole_folder_can_be_sent(bench: Bench) -> None:
    alpha = bench.folder("Alpha")
    for name in ("a", "b", "c"):
        bench.add(name, f"Réunion {name}", ["Texte."])
        bench.move(name, alpha)
    assert bench.client.post(f"/api/folders/{alpha}/send", json={}).status_code == 409
    bench.client.put(
        f"/api/folders/{alpha}/knowledge",
        json={"profile_id": bench.profile, "knowledge_id": "kb-alpha", "knowledge_name": "Alpha"},
    )
    for name in ("a", "b", "c"):
        bench.settled(name)
    assert len(bench.server.documents("kb-alpha")) == 3
    assert bench.client.post(f"/api/folders/{alpha}/send", json={}).status_code == 202
    bench.wait(lambda: bench.client.get("/api/folders").json()[0]["sync"]["sent"] == 3)
    assert len(bench.server.documents("kb-alpha")) == 3
    assert bench.client.get("/api/folders").json()[0]["knowledge_name"] == "Alpha"


def test_bases_are_listed_and_created_through_the_saved_profile(bench: Bench) -> None:
    choices = bench.client.get(f"/api/openwebui/{bench.profile}").json()
    assert [base["name"] for base in choices["bases"]] == ["Alpha", "Perso"]
    assert choices["models"] == ["alpha-assistant", "llama3"]
    created = bench.client.post(
        f"/api/openwebui/{bench.profile}/bases", json={"name": "Réunions 2027"}
    ).json()
    assert bench.server.bases[created["id"]]["name"] == "Réunions 2027"
    assert all(call.authorization == f"Bearer {KEY}" for call in bench.server.calls)

    # An Ollama profile cannot lead to Open WebUI.
    ollama = bench.client.post(
        "/api/ai/profiles",
        json={"name": "Ollama", "base_url": "http://127.0.0.1:9", "model": "m"},
    ).json()["profiles"][-1]["id"]
    folder = bench.folder("Alpha")
    refused = bench.client.put(
        f"/api/folders/{folder}/knowledge", json={"profile_id": ollama, "knowledge_id": "kb-alpha"}
    )
    assert refused.json()["error"]["code"] == "kb_wrong_provider"


def test_the_key_never_leaves_the_server(bench: Bench, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    alpha = bench.folder("Alpha", "kb-alpha")
    bench.add("a", "Comité", ["Budget."])
    bench.move("a", alpha)
    bench.settled("a")
    bench.server.down = True
    bench.client.post("/api/transcriptions/a/knowledge/send", json={})
    bench.wait(lambda: bench.state("a")["attempts"] >= 1)
    bench.server.down = False
    seen = [
        bench.client.get(path).text
        for path in (
            "/api/ai/settings",
            "/api/folders",
            f"/api/openwebui/{bench.profile}",
            "/api/transcriptions/a",
            "/api/transcriptions/a/knowledge",
            "/api/config",
        )
    ]
    seen += [record.getMessage() + str(record.__dict__) for record in caplog.records]
    seen += [file["text"] for file in bench.server.files.values()]
    assert not any(KEY in text for text in seen)
    assert caplog.records  # the sends were logged, without it


def test_the_chat_of_a_linked_folder_uses_its_model_and_its_base(bench: Bench) -> None:
    alpha = bench.folder("Alpha", "kb-alpha", model="alpha-assistant")
    perso = bench.folder("Perso", "kb-perso")
    bench.add("ancien", "Comité de mars", ["Le budget est de 10 k€."])
    bench.add("a", "Comité d'avril", ["Bonjour.", "Karim enverra le devis vendredi."])
    bench.add("p", "Perso", ["Rien."])
    bench.move("ancien", alpha)
    bench.move("a", alpha)
    bench.move("p", perso)
    old = bench.settled("ancien") and bench.app.state.session_factory
    with session_scope(old) as db:
        from app.models import KnowledgeDocument

        old_file = db.get(KnowledgeDocument, "ancien").file_id
    bench.server.sources = [
        {
            "source": {"id": "kb-alpha", "name": "Alpha", "type": "collection"},
            "document": ["Le budget est de 10 k€.", "x"],
            "metadata": [
                {"file_id": old_file, "name": "Comité de mars (2026-03-02).md"},
                {"file_id": "file-inconnu", "name": "Autre réunion.md"},
            ],
        }
    ]
    response = bench.client.post("/api/transcriptions/a/ai/chats", json={"content": "Le budget ?"})
    assert response.status_code == 202, response.text
    chat_id = response.json()["id"]

    def answered():
        last = bench.client.get(f"/api/transcriptions/a/ai/chats/{chat_id}").json()["messages"][-1]
        return last if last["status"] != "pending" else None

    message = bench.wait(answered)
    assert message["status"] == "completed", message
    assert message["content"] == "Le devis part vendredi [1]."
    assert message["sources"] == [
        {"title": "Comité de mars", "transcription_id": "ancien", "excerpt": "Le budget est de 10 k€."},
        {"title": "Autre réunion", "transcription_id": None, "excerpt": "x"},
    ]
    [body] = bench.server.chats
    assert body["model"] == "alpha-assistant"
    assert body["files"] == [{"type": "collection", "id": "kb-alpha"}]
    # The open transcription stays in the context.
    prompt = "\n".join(item["content"] for item in body["messages"])
    assert "[L2]" in prompt and "Karim enverra le devis vendredi." in prompt
    assert "autres réunions du même dossier" in prompt

    # Another folder, another base; without a model of its own, the one of the profile.
    bench.client.post("/api/transcriptions/p/ai/chats", json={"content": "Et ici ?"})
    bench.wait(lambda: len(bench.server.chats) == 2)
    assert bench.server.chats[1]["files"] == [{"type": "collection", "id": "kb-perso"}]
    assert bench.server.chats[1]["model"] == "llama3"


def test_existing_databases_start_without_loss(tmp_path: Path) -> None:
    """A database of the previous version: new tables are added, nothing else changes."""
    app = make_app(tmp_path)
    with TestClient(app):
        pass
    database = tmp_path / "test.db"
    with sqlite3.connect(database) as connection:
        for table in (
            "folders", "transcription_folders", "knowledge_documents", "ai_chat_sources", "skul_notes"
        ):
            connection.execute(f"DROP TABLE {table}")
        connection.execute(
            "INSERT INTO transcriptions (id, title, source, status, stage, progress, stage_events,"
            " has_video, has_audio, segment_count, created_at, updated_at)"
            " VALUES ('old', 'Ancienne', 'upload', 'completed', 'completed', 100, '[]', 1, 1, 0,"
            " '2026-01-01 10:00:00', '2026-01-01 10:00:00')"
        )
    with TestClient(make_app(tmp_path)) as client:
        old = client.get("/api/transcriptions/old").json()
        assert (old["title"], old["folder_id"], old["knowledge"]) == ("Ancienne", None, None)
        assert client.get("/api/folders").json() == []
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    assert {
        "folders", "transcription_folders", "knowledge_documents", "ai_chat_sources", "skul_notes"
    } <= tables
