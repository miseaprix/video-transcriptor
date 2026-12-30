"""Actions and decisions: what is said, corrections of the user, new generations."""

from __future__ import annotations

import json

from fake_model import Call, Reply
from test_ai_summary import numbers


def extraction(actions: list | None = None, decisions: list | None = None) -> Reply:
    return Reply(json.dumps({"actions": actions or [], "decisions": decisions or []}))


def action(text: str, segment: int = 2, owner: str | None = None, due: str | None = None) -> dict:
    return {"segment": segment, "text": text, "owner": owner, "due": due}


def generate(ai, existing: str = "ask", transcription_id: str | None = None) -> list[dict]:
    response = ai.post("/actions", {"existing": existing}, transcription_id)
    assert response.status_code == 202, response.text
    assert ai.job("actions", transcription_id)["status"] == "completed"
    return ai.state(transcription_id)["items"]


def test_owner_and_due_date_must_be_said(ai) -> None:
    ai.server.reply = lambda _call: extraction(
        [
            action("Envoyer le devis", owner="Karim", due="vendredi"),
            action("Réserver la salle", owner="Julie", due="demain"),
            action("Relire le contrat", owner="quelqu'un", due="null"),
            action("Ligne inventée", segment=77),
        ],
        [{"segment": 1, "text": "Le devis est accepté."}, {"segment": 88, "text": "Inventée"}],
    )
    items = generate(ai)
    assert [(i["kind"], i["text"], i["owner"], i["due"], i["start"], i["done"]) for i in items] == [
        ("decision", "Le devis est accepté.", None, None, 0.0, False),
        ("action", "Envoyer le devis", "Karim", "vendredi", 5.0, False),
        ("action", "Réserver la salle", None, None, 5.0, False),
        ("action", "Relire le contrat", None, None, 5.0, False),
    ]
    assert ai.state()["actions"]["model"] == "petit:latest"


def test_nothing_found_is_a_result(ai) -> None:
    ai.server.reply = lambda _call: extraction()
    assert generate(ai) == []
    assert ai.state()["actions"]["parts"] == 1


def test_long_transcript_merges_duplicates(ai) -> None:
    long = ai.add_long()

    def reply(call: Call) -> Reply:
        found = numbers(call)
        return extraction(
            [action("Préparer la livraison", found[0]), action(f"Tâche n° {found[-1]}", found[-1])]
        )

    ai.server.reply = reply
    items = generate(ai, transcription_id=long)
    texts = [item["text"] for item in items]
    assert texts.count("Préparer la livraison") == 1
    assert ai.state(long)["actions"]["parts"] > 1


def test_new_generation_never_erases_changes_silently(ai) -> None:
    ai.server.reply = lambda _call: extraction(
        [action("Envoyer le devis", 2), action("Appeler le client", 1)],
        [{"segment": 1, "text": "Le budget est validé."}, {"segment": 2, "text": "Pas de retard."}],
    )
    by_text = {item["text"]: item["id"] for item in generate(ai)}
    changed = ai.client.patch(
        ai.url(f"/items/{by_text['Envoyer le devis']}"),
        json={"text": "Envoyer le devis signé", "owner": " Sophie ", "done": True},
    )
    assert changed.json() == {
        "id": by_text["Envoyer le devis"],
        "kind": "action",
        "text": "Envoyer le devis signé",
        "owner": "Sophie",
        "proposed_owner": None,
        "proposed_by_name": False,
        "due": None,
        "start": 5.0,
        "done": True,
        "modified": True,
    }
    assert ai.client.delete(ai.url(f"/items/{by_text['Pas de retard.']}")).status_code == 204
    added = ai.client.post(
        ai.url("/items"), json={"kind": "action", "text": "Écrire la note", "start": 7.2}
    )
    assert added.status_code == 201 and added.json()["start"] == 5.0

    refused = ai.post("/actions")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "ai_items_modified"
    assert refused.json()["error"]["details"]["modified"] == 3

    # Keep: corrections stay, without duplicate, and the removed decision stays removed.
    kept = {item["text"] for item in generate(ai, "keep")}
    assert kept == {
        "Envoyer le devis signé",
        "Écrire la note",
        "Appeler le client",
        "Le budget est validé.",
    }
    replaced = {item["text"] for item in generate(ai, "replace")}
    assert replaced == {
        "Envoyer le devis",
        "Appeler le client",
        "Le budget est validé.",
        "Pas de retard.",
    }


def test_change_made_during_a_replacement_survives(ai) -> None:
    ai.server.reply = lambda _call: extraction([action("Envoyer le devis", 2)])
    item = generate(ai)[0]
    ai.server.reply = lambda _call: Reply(extraction([action("Tout autre chose", 1)]).text, delay=0.5)
    ai.post("/actions", {"existing": "replace"})
    ai.wait(lambda: ai.server.running)
    ai.client.patch(ai.url(f"/items/{item['id']}"), json={"done": True})
    ai.job("actions")
    assert {i["text"]: i["done"] for i in ai.state()["items"]} == {
        "Envoyer le devis": True,
        "Tout autre chose": False,
    }


def test_failure_keeps_the_list(ai) -> None:
    ai.server.reply = lambda _call: extraction([action("Envoyer le devis", 2)])
    generate(ai)
    ai.server.reply = lambda _call: Reply("rien")
    ai.post("/actions")
    assert ai.job("actions")["status"] == "failed"
    assert len(ai.state()["items"]) == 1


def test_item_validation(ai) -> None:
    other = ai.add(["Autre."], "autre")
    item = ai.post("/items", {"kind": "action", "text": "Une tâche"}).json()
    assert item["start"] is None
    assert ai.client.patch(ai.url(f"/items/{item['id']}"), json={"text": " "}).status_code == 422
    foreign = ai.client.patch(ai.url(f"/items/{item['id']}", other), json={"done": True})
    assert foreign.status_code == 404
    assert ai.post("/items", {"kind": "autre", "text": "x"}).status_code == 422
