"""Corrected terms: whole words, applied when shown, undone, and the owners chosen by hand."""

from __future__ import annotations

import sqlite3

import pytest
from fake_model import Reply
from test_ai_actions import action, extraction, generate
from test_ai_summary import report
from test_ai_voices import rename, voices

from app.database import session_scope
from app.models import AiCorrection, AiItem, Segment
from app.services.ai.corrections import MAX_TEXT_CHARS, Correction, Corrections


@pytest.mark.parametrize(
    ("old", "new", "text", "expected", "count"),
    [
        ("quentau", "Kanto", "Quentau et QUENTAU, quentau.", "Kanto et Kanto, Kanto.", 3),
        # Whole words only, accents included.
        ("cote", "cotation", "La cote, côté écoté, cotes", "La cotation, côté écoté, cotes", 1),
        ("rendu", "X", "Le compte-rendu rendu.", "Le compte-rendu X.", 1),
        ("Claude", "X", "CLAUDE.md de Claude.", "CLAUDE.md de X.", 1),
        ("équipe", "Équipe A", "L’équipe et l'équipe", "L’Équipe A et l'Équipe A", 2),
        ("café", "thé", "Un cafe\u0301 !", "Un thé !", 1),
        # Either apostrophe, any space.
        ("l'API web", "l'interface", "l’API\u00a0web", "l'interface", 1),
        # Beginning of a sentence, but never inside a brand.
        ("tecnique", "technique", "Tecnique et tecnique", "Technique et technique", 2),
        ("aifone", "iPhone", "Aifone", "iPhone", 1),
        # The good term already there is not corrected twice.
        ("Martin", "Jean Martin", "Jean Martin et Martin", "Jean Martin et Jean Martin", 1),
        ("Martin", "Martin Roy", "Martin Roy, Martin", "Martin Roy, Martin Roy", 1),
        ("claude code", "Claude", "Claude Code et Claude", "Claude et Claude", 1),
        ("anthropic", "Anthropic", "ANTHROPIC, Anthropic", "Anthropic, Anthropic", 1),
        # Data, never a pattern nor a replacement template.
        ("C++ (.*)", r"\1 \g<0>", "Du C++ (.*) ici, C++ non", r"Du \1 \g<0> ici, C++ non", 1),
    ],
)
def test_replacement(old: str, new: str, text: str, expected: str, count: int) -> None:
    correction = Correction(old, new)
    assert correction.replace(text) == (expected, count)
    assert correction.replace(expected)[0] == expected


def test_a_chain_of_corrections_cannot_explode() -> None:
    chain = Corrections([(f"m{i}", " ".join([f"m{i + 1}"] * 12)) for i in range(100)])
    assert len(chain.text("m0")) <= MAX_TEXT_CHARS


def correct(ai, old: str, new: str) -> dict:
    response = ai.post("/corrections", {"old": old, "new": new})
    assert response.status_code == 201, response.text
    return response.json()


def item(ai) -> dict:
    return ai.state()["items"][0]


@pytest.fixture()
def named(ai):
    """Alice commits to an action whose words are the misheard ones."""
    ai.id = ai.add(
        ["Qui relance Quentau ?", "Je vais relancer Quentau vendredi.", "Merci."], "termes"
    )
    voices(ai, names={"2": "Alice"})
    ai.server.reply = lambda _call: extraction(
        [action("Relancer Quentau", 2, due="vendredi")],
        [{"segment": 1, "text": "Quentau est retenu."}],
    )
    generate(ai)
    return ai


def test_everywhere_then_undone(named) -> None:
    before = named.state()
    named.server.reply = lambda _call: Reply(
        report(context="Avec quentau.", key_points=[{"text": "Quentau répond.", "segment": 1}])
    )
    named.post("/summary")
    assert named.job("summary")["status"] == "completed"
    preview = named.post("/corrections/preview", {"old": " quentau ", "new": "Kanto"}).json()
    assert preview["places"] == {"summary": 2, "action": 1, "decision": 1}
    assert preview["count"] == 4
    assert named.state()["items"] == before["items"]

    row = correct(named, "quentau", "Kanto")
    state = named.state()
    assert state["corrections"] == [row]
    assert state["summary"]["content"]["context"] == "Avec Kanto."
    assert state["summary"]["content"]["key_points"][0]["text"] == "Kanto répond."
    assert [i["text"] for i in state["items"]] == ["Kanto est retenu.", "Relancer Kanto"]
    assert all(i["modified"] is False for i in state["items"])
    # The transcript and its exports stay the original.
    with session_scope(named.app.state.session_factory) as db:
        said = [s.text for s in db.query(Segment).filter_by(transcription_id=named.id)]
    assert sum("Quentau" in text for text in said) == 2

    # A new generation writes the wrong term again, and the correction still applies.
    named.server.reply = lambda _call: extraction([action("Rappeler Quentau", 2)])
    assert generate(named)[0]["text"] == "Rappeler Kanto"
    assert generate(named, "replace")[0]["text"] == "Rappeler Kanto"
    url = named.url(f"/corrections/{row['id']}")
    assert named.client.delete(url).status_code == 204
    assert named.client.delete(url).status_code == 404
    assert item(named)["text"] == "Rappeler Quentau"
    assert named.state()["summary"]["content"]["context"] == "Avec quentau."


def the_action(ai) -> dict:
    return next(i for i in ai.state()["items"] if i["kind"] == "action")


def test_the_proposed_owner_survives_a_correction_and_an_edit(named) -> None:
    assert the_action(named)["proposed_owner"] == "Alice"
    row = correct(named, "Quentau", "Kanto")
    assert the_action(named)["proposed_owner"] == "Alice"
    url = named.url(f"/items/{the_action(named)['id']}")
    # The form sends every field back, with the text as it is shown.
    named.client.patch(url, json={"text": "Relancer Kanto", "due": "lundi"})
    changed = named.client.patch(url, json={"text": "Relancer Kanto au téléphone"}).json()
    assert changed["text"] == "Relancer Kanto au téléphone"
    shown = the_action(named)
    assert (shown["owner"], shown["proposed_owner"]) == (None, "Alice")
    # No duplicate of an edited action, and the correction is undone there too.
    named.server.reply = lambda _call: extraction([action("Relancer Quentau", 2)])
    assert [i["text"] for i in generate(named, "keep")] == ["Relancer Kanto au téléphone"]
    named.client.delete(named.url(f"/corrections/{row['id']}"))
    assert the_action(named)["text"] == "Relancer Quentau au téléphone"


def test_an_action_already_edited_is_corrected_and_given_back(named) -> None:
    url = named.url(f"/items/{the_action(named)['id']}")
    named.client.patch(url, json={"text": "Rappeler Quentau ce soir", "done": True})
    row = correct(named, "Quentau", "Kanto")
    shown = the_action(named)
    assert (shown["text"], shown["done"]) == ("Rappeler Kanto ce soir", True)
    # A term typed by the user which no correction had put there stays as typed.
    named.client.patch(url, json={"text": "Rappeler le client"})
    named.client.patch(url, json={"text": "Rappeler Kanto"})
    named.client.delete(named.url(f"/corrections/{row['id']}"))
    assert the_action(named)["text"] == "Rappeler Kanto"


def test_plurals_are_announced_not_replaced(named) -> None:
    named.post("/items", {"kind": "decision", "text": "Deux agens et un agen."})
    preview = named.post("/corrections/preview", {"old": "agen", "new": "agent"}).json()
    assert (preview["count"], preview["others"]) == (1, [{"term": "agens", "count": 1}])
    preview = named.post("/corrections/preview", {"old": "agens", "new": "agents"}).json()
    assert (preview["count"], preview["others"]) == (1, [{"term": "agen", "count": 1}])


def test_refused_corrections(named) -> None:
    def refused(old: object, new: object, transcription_id: str | None = None) -> int:
        body = {"old": old, "new": new}
        codes = {
            named.post(path, body, transcription_id).status_code
            for path in ("/corrections/preview", "/corrections")
        }
        assert len(codes) == 1
        return codes.pop()

    for old, new in [("", "a"), ("a", " "), ("Quentau", "Quentau"), ("?", "a"), ("a" * 81, "b")]:
        assert refused(old, new) == 422
    assert refused(None, 3) == 422
    assert refused("Quentau", "Kanto", "absente") == 404
    assert named.post("/corrections", {"old": "inconnu", "new": "b"}).status_code == 409
    row = correct(named, "Quentau", "Kanto")
    other = named.url(f"/corrections/{row['id']}", "reunion")
    assert named.client.delete(other).status_code == 404
    with session_scope(named.app.state.session_factory) as db:
        for _ in range(99):
            db.add(AiCorrection(transcription_id=named.id, old="x", new="y"))
    assert named.post("/corrections", {"old": "Kanto", "new": "b"}).status_code == 409


def test_owners_of_actions_and_decisions(named) -> None:
    items = {i["kind"]: i for i in named.state()["items"]}
    assert items["decision"]["proposed_owner"] is None
    for found in items.values():
        url = named.url(f"/items/{found['id']}")
        assert named.client.patch(url, json={"owner": "Alice, Stef"}).json()["owner"] == "Alice, Stef"
        assert named.client.patch(url, json={"owner": "a" * 201}).status_code == 422
    # A free name is corrected like the rest; the name of a voice is left to the voices.
    correct(named, "Stef", "Steph")
    preview = named.post("/corrections/preview", {"old": "Alice", "new": "Alicia"}).json()
    assert preview["count"] == 0
    assert {i["owner"] for i in named.state()["items"]} == {"Alice, Steph"}
    # What is chosen no longer follows the voice.
    rename(named, 2, "Chloé")
    assert {i["owner"] for i in named.state()["items"]} == {"Alice, Steph"}
    named.client.patch(url, json={"owner": ""})
    assert sorted(i["owner"] or "" for i in named.state()["items"]) == ["", "Alice, Steph"]


def test_deleting_a_transcription_erases_its_corrections(named) -> None:
    correct(named, "Quentau", "Kanto")
    assert named.client.delete(f"/api/transcriptions/{named.id}").status_code == 200
    with session_scope(named.app.state.session_factory) as db:
        assert db.query(AiCorrection).count() == 0


def test_an_existing_database_gets_the_table_and_the_old_version_still_reads_it(
    named, tmp_path
) -> None:
    """The text of the items stays the original one: an older version just ignores the table."""
    from app.config import Settings
    from app.database import create_db_engine

    path = tmp_path / "test.db"
    with sqlite3.connect(path) as raw:
        raw.execute("DROP TABLE ai_corrections")
    create_db_engine(Settings(_env_file=None, data_dir=tmp_path, database_url=f"sqlite:///{path}"))
    correct(named, "Quentau", "Kanto")
    with session_scope(named.app.state.session_factory) as db:
        stored = {i.text for i in db.query(AiItem).filter_by(transcription_id=named.id)}
    assert stored == {"Relancer Quentau", "Quentau est retenu."}
