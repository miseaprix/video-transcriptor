"""Separation of the voices: attribution, names, merges, corrections, background run."""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

from app.database import session_scope
from app.models import Segment, Transcription, TranscriptionVoices
from app.services import voice_jobs, voice_models
from app.services.voices import Word, attribute


def words(text: str, start: float, step: float = 0.5) -> list[dict]:
    return [
        {"word": f" {word}", "start": start + i * step, "end": start + (i + 1) * step}
        for i, word in enumerate(text.split())
    ]


# One segment each 10 s; the last one is shared by two voices, as Whisper often does.
TEXTS = [
    "Bonjour nous commençons la réunion",
    "Le budget est validé pour mars",
    "Merci je prends la suite maintenant",
    "Tu confirmes la date oui je confirme",
]
TURNS = [[0, 4, 1], [10, 14, 2], [20, 24, 3], [30, 32, 1], [32, 34, 2]]


class Bench:
    def __init__(self, client, app, video) -> None:
        self.client, self.app, self.id = client, app, "reunion"
        runner = app.state.voice_runner
        self.runner = runner
        media = app.state.settings.media_dir / "transcriptions" / self.id
        media.mkdir(parents=True)
        (media / "source.mp4").write_bytes(video.read_bytes())
        with session_scope(app.state.session_factory) as db:
            db.add(
                Transcription(
                    id=self.id,
                    title="Réunion",
                    status="completed",
                    segment_count=len(TEXTS),
                    playback_path=str(media / "source.mp4"),
                    duration_seconds=40,
                    segments=[
                        Segment(
                            index=i,
                            start_seconds=i * 10,
                            end_seconds=i * 10 + 4,
                            text=text,
                            words=words(text, i * 10),
                        )
                        for i, text in enumerate(TEXTS)
                    ],
                )
            )
        self.turns(TURNS)

    def worker(self, script: str) -> None:
        """Replace the model by a small script, still in a separate process."""
        self.runner._command = lambda audio, clusters: [sys.executable, "-c", script]

    def turns(self, turns: list) -> None:
        self.worker(f"print({json.dumps(json.dumps({'progress': 50}))}); "
                    f"print({json.dumps(json.dumps({'turns': turns}))})")

    def url(self, path: str = "") -> str:
        return f"/api/transcriptions/{self.id}/voices{path}"

    def state(self) -> dict:
        return self.client.get(self.url()).json()

    def wait(self, *statuses: str) -> dict:
        deadline = time.time() + 60
        while (state := self.state())["status"] not in statuses:
            assert time.time() < deadline, state["status"]
            time.sleep(0.02)
        return state

    def separate(self, **body) -> dict:
        response = self.client.post(self.url(), json=body)
        assert response.status_code == 202, response.text
        return self.wait("completed")

    def put(self, path: str, status: int = 200, **body) -> dict:
        response = self.client.put(self.url(path), json=body)
        assert response.status_code == status, response.text
        return response.json()

    def name(self, person: int, name: str, status: int = 200, merge: bool = False) -> dict:
        return self.put(f"/people/{person}/name", status, name=name, merge=merge)

    def passage(self, segment: int, name: str, line: int = 0, status: int = 200, **body) -> dict:
        lines = self.state()["segments"].get(str(segment))
        last = len(TEXTS[segment].split()) - 1
        found = lines[line] if lines else {"first": 0, "last": last}
        return self.put(
            "/passages", status, segment=segment, first=found["first"], last=found["last"],
            name=name, **body,
        )

    def reset(self, segment: int, line: int = 0) -> dict:
        found = self.state()["segments"][str(segment)][line]
        response = self.client.post(
            self.url("/passages/reset"),
            json={"segment": segment, "first": found["first"], "last": found["last"]},
        )
        assert response.status_code == 200, response.text
        return response.json()


def shown(state: dict) -> list[list[str]]:
    """Names in front of each segment."""
    names = {person["id"]: person["label"] for person in state["people"]}
    names[0] = "Intervenant inconnu"
    return [[names[line["person"]] for line in lines] for lines in state["segments"].values()]


def people(state: dict) -> dict[str, dict]:
    return {person["label"]: person for person in state["people"]}


@pytest.fixture()
def bench(app_client, sample_video, monkeypatch):
    monkeypatch.setattr(voice_models, "problem", lambda _directory: None)
    return Bench(*app_client, sample_video)


# ----------------------------------------------------------------------
# Attribution
# ----------------------------------------------------------------------
def test_words_go_to_the_turn_they_overlap_or_the_nearest_one():
    turns = [[0, 2, 1], [1.5, 6, 2], [60, 61, 3]]
    cases = [(0, 1, 1), (1.6, 3, 2), (6.5, 7, 2), (30, 31, 0), (58.5, 59, 3), (4, 4, 2)]
    for start, end, voice in cases:
        assert attribute([[Word("x", start, end)]], turns) == [[voice]], (start, end)
    assert attribute([[Word("x", 0, 1)]], []) == [[0]]


def test_one_word_is_not_enough_to_change_speaker():
    sentence = [Word("x", i, i + 1) for i in range(6)]
    assert attribute([sentence], [[0, 3, 1], [3, 4, 2], [4, 6, 1]]) == [[1] * 6]
    assert attribute([sentence], [[0, 1, 2], [1, 6, 1]]) == [[1] * 6]
    assert attribute([sentence], [[0, 2, 2], [2, 6, 1]]) == [[2, 2, 1, 1, 1, 1]]


def test_a_word_is_never_cut_between_two_speakers():
    texts = [" moi", " je", " c", "'est", " facile", " non", " ?", " si", " si"]
    sentence = [Word(text, i, i + 1) for i, text in enumerate(texts)]
    turns = [[0, 3, 1], [3, 6, 2], [6, 9, 1]]
    assert attribute([sentence], turns) == [[1, 1, 1, 1, 2, 2, 2, 1, 1]]


def test_a_segment_without_usable_words_stays_whole(bench):
    with session_scope(bench.app.state.session_factory) as db:
        segment = db.query(Segment).filter_by(index=3).one()
        segment.words = segment.words[:2]
    lines = bench.separate()["segments"]["3"]
    assert [(line["first"], line["last"], line["text"]) for line in lines] == [(0, 0, TEXTS[3])]


# ----------------------------------------------------------------------
# Separation
# ----------------------------------------------------------------------
def test_separation_shows_voices_and_leaves_the_transcription_alone(bench):
    before = bench.client.get(f"/api/transcriptions/{bench.id}").json()
    assert bench.state()["status"] == "idle" and not bench.state()["separated"]
    state = bench.separate(people=2)
    assert state["separated"] and state["requested"] == 2
    assert shown(state) == [
        ["Intervenant 1"], ["Intervenant 2"], ["Intervenant 3"], ["Intervenant 1", "Intervenant 2"],
    ]
    assert [line["text"] for line in state["segments"]["3"]] == [
        "Tu confirmes la date", "oui je confirme",
    ]
    voice = people(state)["Intervenant 1"]
    assert voice["seconds"] == 6 and voice["short"] and not voice["named"]
    assert voice["voices"][0]["extracts"] == [[0, 4], [30, 32]]
    assert bench.client.get(f"/api/transcriptions/{bench.id}").json() == before
    assert not list((bench.app.state.settings.media_dir / ".tmp").glob("voices-*"))


def test_number_of_people_gives_two_more_voices(bench):
    asked = []
    command = bench.runner._command
    bench.runner._command = lambda audio, clusters: asked.append(clusters) or command(audio, clusters)
    bench.separate(people=5)
    bench.separate()
    assert asked == [7, voice_jobs.DEFAULT_PEOPLE + 2]


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ("import sys; sys.exit(3)", "La transcription n'a pas changé"),
        ("print('{\"turns\": []}')", "Aucune voix"),
        ("print('pas du json')", "La transcription n'a pas changé"),
        ("import os; os.kill(os.getpid(), 9)", "mémoire"),
    ],
)
def test_a_failure_is_explained_and_keeps_the_previous_result(bench, script, message):
    bench.separate()
    expected = bench.name(1, "Alice")
    bench.worker(script)
    assert bench.client.post(bench.url(), json={"replace": True}).status_code == 202
    state = bench.wait("failed")
    assert message in state["error_message"]
    assert state["segments"] == expected["segments"] and state["people"] == expected["people"]


def test_cancel_kills_the_process(bench, tmp_path):
    marker = tmp_path / "pid"
    bench.worker(
        f"import os, time; open({str(marker)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    )
    bench.client.post(bench.url(), json={})
    deadline = time.time() + 60
    while not (marker.is_file() and marker.read_text()):
        assert time.time() < deadline
        time.sleep(0.02)
    assert bench.client.post(bench.url(), json={}).json()["error"]["code"] == "voices_busy"
    assert bench.client.post(bench.url("/cancel"), json={}).json()["status"] == "cancelled"
    deadline = time.time() + 60
    while bench.runner._process is not None:
        assert time.time() < deadline
        time.sleep(0.02)
    with pytest.raises(ProcessLookupError):
        os.kill(int(marker.read_text()), 0)
    bench.turns(TURNS)
    assert bench.separate()["error_message"] is None


def test_deleting_a_transcription_stops_and_deletes_its_voices(bench):
    bench.separate()
    bench.worker("import time; time.sleep(60)")
    bench.client.post(bench.url(), json={})
    assert bench.client.delete(f"/api/transcriptions/{bench.id}").status_code == 200
    with session_scope(bench.app.state.session_factory) as db:
        assert db.query(TranscriptionVoices).count() == 0
    assert bench.client.get(bench.url()).status_code == 404


def test_a_restart_marks_the_run_as_interrupted(bench):
    bench.separate()
    with session_scope(bench.app.state.session_factory) as db:
        db.get(TranscriptionVoices, bench.id).status = "running"
    bench.runner.recover()
    state = bench.state()
    assert state["status"] == "failed" and "redémarrage" in state["error_message"]
    assert len(state["people"]) == 3


def test_missing_or_altered_models_are_refused(app_client, sample_video):
    bench = Bench(*app_client, sample_video)
    response = bench.client.post(bench.url(), json={})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "voices_unavailable"
    directory = bench.app.state.settings.voice_models_dir
    directory.mkdir()
    for name in voice_models.MODELS:
        (directory / name).write_bytes(b"autre chose")
    assert bench.client.post(bench.url(), json={}).status_code == 503


# ----------------------------------------------------------------------
# Names and merges
# ----------------------------------------------------------------------
def test_a_name_appears_everywhere_and_is_stored_once(bench):
    bench.separate()
    state = bench.passage(0, "  Alice   Martin ", scope="voice")
    assert shown(state)[0] == ["Alice Martin"] and shown(state)[3][0] == "Alice Martin"
    assert "Alice Martin" in people(state)
    with session_scope(bench.app.state.session_factory) as db:
        row = db.get(TranscriptionVoices, bench.id)
        assert row.names == {"1": "Alice Martin"} and row.corrections == []
    assert shown(bench.name(1, ""))[0] == ["Intervenant 1"]


def test_the_same_name_merges_two_voices_once_accepted_and_can_be_undone(bench):
    bench.separate()
    bench.name(1, "Alice Martin")
    bench.name(3, "Alicia")
    refused = bench.passage(2, "alice  MARTIN", scope="voice", status=409)["error"]
    assert refused["code"] == "voices_same_name" and refused["details"]["name"] == "Alice Martin"
    assert shown(bench.state())[2] == ["Alicia"]
    state = bench.passage(2, "alice  MARTIN", scope="voice", merge=True)
    assert shown(state)[2] == ["Alice Martin"]
    merged = people(state)["Alice Martin"]
    assert merged["seconds"] == 10
    assert [(v["id"], v["linked"]) for v in merged["voices"]] == [(1, False), (3, True)]
    state = bench.put("/people/3/same-as", person=None)
    assert shown(state)[0] == ["Alice Martin"] and shown(state)[2] == ["Alicia"]


def test_same_person_as_keeps_the_name_whatever_the_order(bench):
    bench.separate()
    bench.name(3, "Chloé")
    state = bench.put("/people/3/same-as", person=1)
    assert shown(state)[0] == shown(state)[2] == ["Chloé"]
    bench.put("/people/1/same-as", person=3, status=409)
    bench.put("/people/2/same-as", person=3)
    state = bench.put("/people/1/same-as", person=None)
    assert shown(state)[:3] == [["Intervenant 1"], ["Chloé"], ["Chloé"]]


# ----------------------------------------------------------------------
# Corrections
# ----------------------------------------------------------------------
def test_a_correction_changes_one_passage_only(bench):
    bench.separate()
    bench.name(1, "Alice")
    before = bench.name(2, "Bruno")
    state = bench.passage(3, "bruno")  # known person, first of the two lines
    assert shown(state) == [["Alice"], ["Bruno"], ["Intervenant 3"], ["Bruno", "Bruno"]]
    assert [line["corrected"] for line in state["segments"]["3"]] == [True, False]
    assert state["people"] == before["people"]
    assert bench.reset(3) == before


def test_each_line_of_a_shared_segment_is_corrected_alone(bench):
    bench.separate()
    state = bench.passage(3, "Dina", line=1)  # someone who has no voice
    assert shown(state)[3] == ["Intervenant 1", "Dina"]
    assert people(state)["Dina"]["voices"] == [] and people(state)["Dina"]["seconds"] == 0
    state = bench.passage(3, "Intervenant 3", line=0)
    assert shown(state)[3] == ["Intervenant 3", "Dina"]
    state = bench.reset(3, line=1)
    assert shown(state)[3] == ["Intervenant 3", "Intervenant 2"]
    assert "Dina" not in people(state)  # nothing is left under this name


def test_a_correction_survives_names_and_merges_of_the_voice(bench):
    bench.separate()
    bench.passage(0, "Dina")
    bench.name(1, "Alice")
    state = bench.put("/people/1/same-as", person=2)
    assert shown(state) == [["Dina"], ["Alice"], ["Intervenant 3"], ["Alice"]]
    assert shown(bench.passage(1, "Intervenant inconnu"))[1] == ["Intervenant inconnu"]


def test_naming_the_whole_voice_from_a_corrected_passage(bench):
    bench.separate()
    bench.passage(0, "Dina")
    state = bench.passage(0, "Alice", scope="voice")
    assert shown(state)[0] == ["Alice"] and shown(state)[3][0] == "Alice"
    assert not state["segments"]["0"][0]["corrected"]


# ----------------------------------------------------------------------
# Names given before the separation, then new separations
# ----------------------------------------------------------------------
def test_names_given_before_the_separation_name_the_voices(bench):
    state = bench.passage(0, "Alice")
    assert not state["separated"] and shown(state)[:2] == [["Alice"], ["Intervenant inconnu"]]
    bench.passage(1, "Bruno", status=409, scope="voice")
    state = bench.separate()
    assert shown(state) == [["Alice"], ["Intervenant 2"], ["Intervenant 3"], ["Alice", "Intervenant 2"]]


def test_different_names_on_one_voice_are_not_decided(bench):
    bench.passage(0, "Alice")
    bench.passage(1, "Bruno")
    bench.turns([[0, 14, 1], [20, 24, 2], [30, 34, 1]])
    state = bench.separate()
    assert shown(state) == [["Alice"], ["Bruno"], ["Intervenant 2"], ["Intervenant 1"]]
    assert people(state)["Intervenant 1"]["doubts"] == ["Alice", "Bruno"]
    assert people(bench.name(1, "Chloé"))["Chloé"]["doubts"] == []


def test_a_new_separation_warns_then_keeps_names_and_corrections(bench):
    bench.separate()
    bench.name(1, "Alice")
    bench.name(2, "Bruno")
    bench.passage(2, "Dina")
    refused = bench.client.post(bench.url(), json={})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "voices_modified"
    # The same people, numbered and cut differently.
    bench.turns([[0, 4, 1], [10, 14, 2], [20, 24, 3], [30, 32, 4], [32, 34, 2]])
    state = bench.separate(replace=True)
    assert shown(state) == [["Alice"], ["Bruno"], ["Dina"], ["Alice", "Bruno"]]
    assert people(state)["Dina"]["seconds"] == 4  # every word of this voice was given to Dina
    # Alice and Bruno mixed in one voice: nothing is decided.
    bench.turns([[0, 14, 1], [20, 24, 2], [30, 34, 1]])
    state = bench.separate(replace=True)
    assert shown(state) == [["Intervenant 1"], ["Intervenant 1"], ["Dina"], ["Intervenant 1"]]
    assert people(state)["Intervenant 1"]["doubts"] == ["Alice", "Bruno"]


# ----------------------------------------------------------------------
# Inputs
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "path", "body", "status"),
    [
        ("post", "", {"people": 0}, 422),
        ("post", "", {"people": 21}, 422),
        ("post", "", {"people": "beaucoup"}, 422),
        ("put", "/people/1/name", {"name": "x" * 81}, 422),
        ("put", "/people/1/name", {"name": "a\u0000b"}, 422),
        ("put", "/people/1/name", {"name": "a\u202eb"}, 422),
        ("put", "/people/1/name", {"name": "Intervenant 12"}, 422),
        ("put", "/people/1/name", {"name": "intervenant  INCONNU"}, 422),
        ("put", "/people/0/name", {"name": "Alice"}, 404),
        ("put", "/people/99/name", {"name": "Alice"}, 404),
        ("put", "/people/abc/name", {"name": "Alice"}, 422),
        ("put", "/people/1/same-as", {"person": 1}, 409),
        ("put", "/people/1/same-as", {"person": 99}, 404),
        ("put", "/people/1/same-as", {"person": None}, 409),
        ("put", "/people/1/same-as", {}, 422),
        ("put", "/passages", {"segment": 0, "first": 0, "last": 99, "name": "A"}, 404),
        ("put", "/passages", {"segment": 0, "first": 3, "last": 2, "name": "A"}, 404),
        ("put", "/passages", {"segment": 99, "first": 0, "last": 0, "name": "A"}, 404),
        ("put", "/passages", {"segment": -1, "first": 0, "last": 0, "name": "A"}, 422),
        ("put", "/passages", {"segment": 0, "first": 0, "last": 0, "name": " "}, 422),
        ("put", "/passages", {"segment": 0, "first": 0, "last": 0, "name": "A", "scope": "x"}, 422),
        ("post", "/passages/reset", {"segment": 0, "first": 0, "last": 99}, 404),
    ],
)
def test_invalid_inputs_change_nothing(bench, method, path, body, status):
    before = bench.separate()
    assert getattr(bench.client, method)(bench.url(path), json=body).status_code == status
    assert bench.state() == before


def test_other_sites_and_unknown_transcriptions_are_refused(bench):
    plain = {"content": "{}", "headers": {"content-type": "text/plain"}}
    assert bench.client.post(bench.url(), **plain).status_code == 415
    assert bench.client.put(bench.url("/passages"), **plain).status_code == 415
    for path in ("", "/cancel"):
        url = f"/api/transcriptions/inconnue/voices{path}"
        assert bench.client.post(url, json={}).status_code == 404
    with session_scope(bench.app.state.session_factory) as db:
        db.get(Transcription, bench.id).status = "processing"
    assert bench.client.post(bench.url(), json={}).status_code == 409
