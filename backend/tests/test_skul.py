"""The reports of a folder as notes of Skul (a fake obsidian-mcp)."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database import session_scope
from app.models import (
    AiDocument,
    AiItem,
    Segment,
    SkulNote,
    Transcription,
    TranscriptionVoices,
)
from fake_skul import INDEX, TOKEN, FakeSkul
from test_knowledge import make_app

SECRET_TALK = "Phrase confidentielle prononcée en réunion."


class Bench:
    def __init__(self, client: TestClient, app, server: FakeSkul) -> None:
        self.client, self.app, self.server = client, app, server

    def configure(self, token: str = TOKEN) -> dict:
        response = self.client.put(
            "/api/skul",
            json={"url": self.server.url, "public_url": "https://transcribe.test", "token": token},
        )
        assert response.status_code == 200, response.text
        return response.json()

    def folder(self, name: str, **skul) -> str:
        folders = self.client.post("/api/folders", json={"name": name}).json()
        folder = next(item for item in folders if item["name"] == name)
        if skul:
            response = self.client.put(f"/api/folders/{folder['id']}/skul", json=skul)
            assert response.status_code == 200, response.text
        return folder["id"]

    def add(self, transcription_id: str, title: str, *, report: bool = True) -> str:
        with session_scope(self.app.state.session_factory) as db:
            db.add(
                Transcription(
                    id=transcription_id,
                    title=title,
                    status="completed",
                    stage="completed",
                    duration_seconds=3_720,
                    segment_count=1,
                    transcript_text=SECRET_TALK,
                    segments=[Segment(index=0, start_seconds=0, end_seconds=4, text=SECRET_TALK)],
                )
            )
            db.flush()
            db.add(TranscriptionVoices(transcription_id=transcription_id, names={"1": "Karim"}))
            if report:
                db.add(
                    AiDocument(
                        transcription_id=transcription_id,
                        kind="summary",
                        model="m",
                        content={
                            "context": "Lancement du projet [[Secret]].",
                            "key_points": [{"text": "Budget validé.", "segment": 0}],
                            "topics": [],
                        },
                    )
                )
                db.add(
                    AiItem(
                        id=f"{transcription_id}-1",
                        transcription_id=transcription_id,
                        kind="action",
                        text="Envoyer le devis",
                        owner="Karim",
                        due="vendredi",
                    )
                )
        return transcription_id

    def move(self, transcription_id: str, folder_id: str | None) -> None:
        response = self.client.put(
            f"/api/transcriptions/{transcription_id}/folder", json={"folder_id": folder_id}
        )
        assert response.status_code == 200, response.text

    def state(self, transcription_id: str) -> dict | None:
        response = self.client.get(f"/api/transcriptions/{transcription_id}/knowledge")
        return response.json()["skul"] if response.status_code == 200 else None

    def wait(self, check, timeout: float = 60.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if found := check():
                return found
            time.sleep(0.02)
        raise AssertionError("Délai dépassé")

    def settled(self, transcription_id: str, status: str = "sent") -> dict:
        return self.wait(
            lambda: (found := self.state(transcription_id)) and found["status"] == status and found
        )

    def note(self) -> tuple[str, dict]:
        [(path, page)] = self.server.notes().items()
        return path, page


@pytest.fixture()
def skul():
    server = FakeSkul()
    yield server
    server.close()


@pytest.fixture()
def bench(tmp_path: Path, skul: FakeSkul):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        yield Bench(client, app, skul)


ALPHA = {"enabled": True, "domain": "personal", "tags": ["alpha", "reunion", "transcribe"],
         "link": INDEX}


def test_the_report_becomes_a_note_with_the_tags_and_the_link(bench: Bench) -> None:
    bench.configure()
    alpha = bench.folder("Alpha", **ALPHA)
    bench.add("a", "Comité / projet")
    bench.move("a", alpha)
    bench.settled("a")

    path, page = bench.note()
    assert path.startswith("wiki/sources/personal/Comité projet (") and path.endswith(").md")
    assert page["frontmatter"]["source_url"] == "https://transcribe.test/transcriptions/a"
    assert page["frontmatter"]["tags"] == ["alpha", "reunion", "transcribe"]
    assert page["frontmatter"]["status"] == "draft"
    body = page["body"]
    assert "- Durée : 1 h 02" in body and "- Participants : Karim" in body
    assert "[Ouvrir dans Transcribe](https://transcribe.test/transcriptions/a)" in body
    assert "- Voir aussi : [[🏢 Alpha - Index]]" in body
    assert "Lancement du projet [ [Secret] ]." in body  # never a link the vault would create
    assert "- Envoyer le devis — Responsable : Karim — Échéance : vendredi" in body
    assert "## Décisions\n\nAucune décision relevée." in body
    assert SECRET_TALK not in body  # the report alone
    assert set(bench.server.pages) == {INDEX, path}  # no empty page created for a link
    assert bench.server.closed  # the MCP session is ended


def test_a_new_report_updates_the_same_note(bench: Bench) -> None:
    bench.configure()
    alpha = bench.folder("Alpha", **ALPHA)
    bench.add("a", "Comité")
    bench.move("a", alpha)
    bench.settled("a")
    path, _ = bench.note()
    with session_scope(bench.app.state.session_factory) as db:
        page = bench.server.pages[path]
        page["body"] += "\n\n## Notes perso\n\nÀ garder."
        db.get_one(AiItem, "a-1").owner = "Sophie"
    writes = len(bench.server.writes())
    bench.app.state.ai_runner.content_changed("a")
    bench.wait(lambda: "Responsable : Sophie" in bench.server.pages[path]["body"])
    bench.settled("a")

    again, page = bench.note()
    assert again == path
    assert page["body"].count("## Actions") == 1
    assert "## Notes perso\n\nÀ garder." in page["body"]  # what Transcribe did not write stays
    assert len(bench.server.writes()) == writes + 2  # ingest answers it exists, then update

    # Nothing changed: nothing is written.
    writes = len(bench.server.writes())
    bench.client.post("/api/transcriptions/a/knowledge/send", json={})
    bench.settled("a")
    time.sleep(0.1)
    assert len(bench.server.writes()) == writes


def test_deleted_or_moved_out_the_note_is_archived_not_erased(bench: Bench) -> None:
    bench.configure()
    alpha = bench.folder("Alpha", **ALPHA)
    other = bench.folder("Perso")  # without Skul
    bench.add("a", "Comité")
    bench.add("b", "Revue")
    bench.move("a", alpha)
    bench.move("b", alpha)
    bench.settled("a")
    bench.settled("b")
    notes = {page["frontmatter"]["source_url"]: path for path, page in bench.server.notes().items()}
    note_a = notes["https://transcribe.test/transcriptions/a"]
    note_b = notes["https://transcribe.test/transcriptions/b"]

    bench.move("a", other)
    bench.settled("a", "archived")
    assert bench.server.pages[note_a]["frontmatter"]["status"] == "archived"
    bench.move("a", alpha)
    bench.settled("a")
    assert bench.server.pages[note_a]["frontmatter"]["status"] == "draft"
    assert len(bench.server.notes()) == 2

    assert bench.client.delete("/api/transcriptions/b").status_code == 200
    bench.wait(lambda: bench.server.pages[note_b]["frontmatter"]["status"] == "archived")

    def gone() -> bool:
        with session_scope(bench.app.state.session_factory) as db:
            return db.get(SkulNote, "b") is None

    bench.wait(gone)
    assert note_b in bench.server.pages


def test_only_the_folders_with_skul_and_a_report_are_sent(bench: Bench) -> None:
    bench.configure()
    alpha = bench.folder("Alpha", **ALPHA)
    perso = bench.folder("Perso")
    bench.add("p", "Perso")
    bench.add("draft", "Sans compte-rendu", report=False)
    bench.move("p", perso)
    bench.move("draft", alpha)
    time.sleep(0.3)
    assert bench.server.notes() == {}
    assert bench.state("p") is None and bench.state("draft") is None
    folders = {item["name"]: item for item in bench.client.get("/api/folders").json()}
    assert folders["Alpha"]["skul"] == ALPHA
    assert folders["Perso"]["skul"]["enabled"] is False


def test_unreachable_skul_is_tried_again_and_a_bad_token_fails(bench: Bench) -> None:
    bench.configure()
    alpha = bench.folder("Alpha", **ALPHA)
    bench.add("a", "Comité")
    bench.server.down = True
    bench.move("a", alpha)
    waiting = bench.wait(lambda: (found := bench.state("a")) and found["attempts"] >= 2 and found)
    assert waiting["status"] == "pending" and "Skul" in waiting["error_message"]
    bench.server.down = False
    bench.settled("a")

    bench.configure(token="mauvais-jeton")
    bench.add("b", "Revue")
    bench.move("b", alpha)
    failed = bench.settled("b", "failed")
    assert failed["attempts"] == 1 and "jeton" in failed["error_message"]
    bench.configure()
    bench.settled("b")  # saving the settings sends again what was waiting


def test_a_missing_link_page_is_refused_without_creating_it(bench: Bench) -> None:
    bench.configure()
    alpha = bench.folder("Alpha", **{**ALPHA, "link": "wiki/projects/inconnu/Index"})
    bench.add("a", "Comité")
    bench.move("a", alpha)
    failed = bench.settled("a", "failed")
    assert "wiki/projects/inconnu/Index.md" in failed["error_message"]
    assert bench.server.notes() == {} and set(bench.server.pages) == {INDEX}


def test_folder_settings_are_checked(bench: Bench) -> None:
    folder = bench.folder("Alpha")
    put = lambda body: bench.client.put(f"/api/folders/{folder}/skul", json=body)  # noqa: E731
    assert put({"enabled": True, "domain": "alpha"}).status_code == 422
    assert put({"enabled": True, "tags": ["deux mots"]}).status_code == 422
    assert put({"enabled": True, "link": "../CLAUDE.md"}).status_code == 422
    assert put({"enabled": True, "link": "/etc/passwd"}).status_code == 422
    assert put({"enabled": True, "tags": ["#alpha", "alpha"]}).json()[0]["skul"]["tags"] == ["alpha"]


def test_the_token_never_leaves_the_server(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    unset = bench.client.post("/api/skul/test", json={})
    assert unset.status_code != 200 and unset.json()["error"]["code"] == "skul_not_configured"
    public = bench.configure()
    assert public["has_token"] is True and public["configured"] is True
    assert bench.client.post("/api/skul/test", json={}).json()["ok"] is True
    alpha = bench.folder("Alpha", **ALPHA)
    bench.add("a", "Comité")
    bench.move("a", alpha)
    bench.settled("a")
    bench.server.status = 500
    bench.client.post("/api/transcriptions/a/knowledge/send", json={})
    seen = [
        bench.client.get("/api/skul").text,
        bench.client.get("/api/folders").text,
        bench.client.get("/api/transcriptions/a").text,
        (bench.app.state.settings.data_dir / "test.db").read_bytes().decode("latin-1"),
    ]
    seen += [record.getMessage() + str(record.__dict__) for record in caplog.records]
    seen += [page["body"] + str(page["frontmatter"]) for page in bench.server.pages.values()]
    assert not any(TOKEN in text for text in seen)
    assert all(call.authorization == f"Bearer {TOKEN}" for call in bench.server.calls)
    # Changing the address of Skul forgets the token: it belongs to the old server.
    moved = bench.client.put(
        "/api/skul", json={"url": "http://127.0.0.2:9/mcp", "public_url": "https://transcribe.test"}
    ).json()
    assert moved["has_token"] is False
