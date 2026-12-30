"""Custom vocabulary: storage, API, engine hints and old databases."""

from __future__ import annotations

import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import AppError
from app.main import create_app
from app.services.engines import EngineChoice, EngineManager, SegmentResult, TranscriptionResult
from app.services.vocabulary import (
    MAX_PROMPT_TOKENS,
    build_prompt,
    clean_terms,
    fit_terms,
    is_vocabulary_echo,
    prompt_every_window,
)

# Schema created by version 1.0.0, before the vocabulary existed.
OLD_SCHEMA = """
CREATE TABLE transcriptions (
    id VARCHAR(36) NOT NULL, title VARCHAR(500) NOT NULL, original_filename VARCHAR(500),
    source VARCHAR(20) NOT NULL, source_url TEXT, source_key VARCHAR(255), file_hash VARCHAR(64),
    status VARCHAR(20) NOT NULL, stage VARCHAR(30) NOT NULL, progress INTEGER NOT NULL,
    error_message TEXT, stage_events JSON NOT NULL, duration_seconds FLOAT, width INTEGER,
    height INTEGER, file_size INTEGER, has_video BOOLEAN NOT NULL, has_audio BOOLEAN NOT NULL,
    source_path TEXT, playback_path TEXT, thumbnail_path TEXT, srt_path TEXT, audio_path TEXT,
    language_code VARCHAR(16), language_probability FLOAT, engine VARCHAR(40),
    model VARCHAR(255), segment_count INTEGER NOT NULL, transcript_text TEXT,
    created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, completed_at DATETIME,
    PRIMARY KEY (id), UNIQUE (source_key), UNIQUE (file_hash)
);
CREATE TABLE segments (
    id INTEGER NOT NULL PRIMARY KEY, transcription_id VARCHAR(36) NOT NULL,
    "index" INTEGER NOT NULL, start_seconds FLOAT NOT NULL, end_seconds FLOAT NOT NULL,
    text TEXT NOT NULL, words JSON,
    CONSTRAINT uq_segment_index UNIQUE (transcription_id, "index"),
    FOREIGN KEY(transcription_id) REFERENCES transcriptions (id) ON DELETE CASCADE
);
INSERT INTO transcriptions (id, title, source, status, stage, progress, stage_events,
    has_video, has_audio, segment_count, transcript_text, created_at, updated_at)
VALUES ('ancienne', 'Réunion', 'upload', 'completed', 'completed', 100, '[]', 1, 1, 1,
    'Bonjour.', '2026-11-01 10:00:00', '2026-11-01 10:00:00');
INSERT INTO segments VALUES (1, 'ancienne', 0, 0.0, 1.0, 'Bonjour.', NULL);
"""


def test_clean_terms() -> None:
    assert clean_terms([" Anthropic , Claude  Code\nCLAUDE.md;anthropic", "", "…", "a\x00b"]) == [
        "Anthropic",
        "Claude Code",
        "CLAUDE.md",
        "a b",
    ]
    with pytest.raises(AppError):
        clean_terms(["x" * 81])
    with pytest.raises(AppError):
        clean_terms([f"terme {index}" for index in range(101)])


def test_fit_terms_drops_the_end_of_the_list() -> None:
    def count(text: str) -> int:
        return len(text.split()) * 10

    terms = [f"t{index}" for index in range(40)]
    kept = fit_terms(terms, count)
    assert kept == terms[:22]
    assert count(build_prompt(kept)) <= MAX_PROMPT_TOKENS
    assert fit_terms([], count) == []


def test_vocabulary_echo() -> None:
    terms = ["Claude Code", "CLAUDE.md"]
    assert is_vocabulary_echo(" CLAUDE.md. Claude Code", terms)
    assert not is_vocabulary_echo("J'utilise Claude Code.", terms)
    assert not is_vocabulary_echo(" ...", terms)


@dataclass(frozen=True)
class Options:
    prompt: object = None
    temperature: float = 0.0


def test_mlx_windows_all_get_the_prompt_and_echoes_are_decoded_again() -> None:
    calls: list[object] = []

    def decode(mel: str, options: Options) -> SimpleNamespace:
        calls.append(options.prompt)
        if mel == "silence":
            return SimpleNamespace(text="Anthropic." if options.prompt else "")
        return SimpleNamespace(text="Anthropic publie un article.")

    wrapped = prompt_every_window(decode, ["Anthropic"])
    assert wrapped("parole", Options(prompt=[1, 2])).text == "Anthropic publie un article."
    assert wrapped("silence", Options(prompt=[])).text == ""
    assert calls == ["Anthropic.", "Anthropic.", None]


class CharTokenizer:
    def encode(self, text: str, add_special_tokens: bool = True) -> SimpleNamespace:
        return SimpleNamespace(ids=list(text))


@pytest.mark.parametrize("terms", [["Anthropic", "CLAUDE.md"], []])
def test_faster_whisper_receives_hotwords(tmp_path: Path, terms: list[str]) -> None:
    pytest.importorskip("faster_whisper")
    received: dict = {}
    positions: list[float] = []

    class Model:
        hf_tokenizer = CharTokenizer()

        def transcribe(self, _path: str, **kwargs):
            received.update(kwargs)
            segments = [SimpleNamespace(start=0.0, end=2.5, text=" Bonjour.", words=None)]
            return iter(segments), SimpleNamespace(language="fr", language_probability=0.9)

    manager = EngineManager(Settings(_env_file=None, data_dir=tmp_path))
    manager._choice = EngineChoice("faster-whisper-cpu", "cpu", "Faster", "medium", "int8", "")
    manager._faster_model = Model()
    manager._faster_model_key = "medium:cpu:int8"
    result = manager.transcribe(
        tmp_path / "a.wav", vocabulary=terms, on_position=positions.append
    )
    assert received.get("hotwords") == ("Anthropic, CLAUDE.md." if terms else None)
    assert "initial_prompt" not in received
    assert result.vocabulary == terms
    assert positions == [2.5]


@pytest.mark.skipif(sys.platform != "darwin", reason="mlx-whisper est réservé à macOS")
def test_mlx_model_is_hinted_then_restored(tmp_path: Path, monkeypatch) -> None:
    mlx_whisper = pytest.importorskip("mlx_whisper")
    import importlib

    module = importlib.import_module("mlx_whisper.transcribe")
    prompts: list[object] = []

    def original(_mel, options: Options) -> SimpleNamespace:
        prompts.append(options.prompt)
        return SimpleNamespace(text="Bonjour à tous.")

    model = SimpleNamespace(is_multilingual=True, num_languages=100, decode=original)
    monkeypatch.setattr(module.ModelHolder, "get_model", classmethod(lambda *_args: model))

    def transcribe(_path: str, **_kwargs):
        model.decode(None, Options())
        model.decode(None, Options())
        return {"segments": [{"start": 0, "end": 1, "text": "Bonjour à tous."}], "language": "fr"}

    monkeypatch.setattr(mlx_whisper, "transcribe", transcribe)
    manager = EngineManager(Settings(_env_file=None, data_dir=tmp_path))
    manager._choice = EngineChoice("mlx-whisper", "metal", "MLX", "modele", "float16", "")
    many = ["Anthropic"] + [f"Terme technique {index}" for index in range(90)]
    result = manager.transcribe(tmp_path / "a.wav", vocabulary=many)
    assert prompts == [build_prompt(result.vocabulary)] * 2
    assert result.vocabulary[0] == "Anthropic"
    assert len(result.vocabulary) < len(many), "les termes en trop sont signalés, pas perdus"
    assert model.decode is original


def test_default_vocabulary_api(app_client) -> None:
    client, _app = app_client
    assert client.get("/api/vocabulary").json()["terms"] == []
    saved = client.put("/api/vocabulary", json={"terms": ["Anthropic", "anthropic", "CLAUDE.md"]})
    assert saved.json()["terms"] == ["Anthropic", "CLAUDE.md"]
    assert client.get("/api/vocabulary").json()["terms"] == ["Anthropic", "CLAUDE.md"]
    refused = client.put("/api/vocabulary", json={"terms": ["x" * 81]})
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "invalid_vocabulary"
    assert client.put("/api/vocabulary", json={"terms": []}).json()["terms"] == []


def test_vocabulary_is_used_and_kept_with_the_transcription(
    app_client, sample_video: Path, poll_completion
) -> None:
    client, app = app_client
    client.put("/api/vocabulary", json={"terms": ["Anthropic", "Claude Code"]})
    received: list[list[str]] = []

    def transcribe(_audio: Path, *, vocabulary: list[str], **_options) -> TranscriptionResult:
        received.append(vocabulary)
        return TranscriptionResult(
            segments=[SegmentResult(start=0.0, end=1.0, text="Bonjour.")],
            language="fr",
            vocabulary=vocabulary[:2],
        )

    app.state.engine.transcribe = transcribe
    response = client.post(
        "/api/transcriptions/upload",
        files={"file": ("a.mp4", sample_video.read_bytes(), "video/mp4")},
        data={"vocabulary": "Kowalczyk, anthropic"},
    )
    assert response.status_code == 202, response.text
    # Changing the default list later must not rewrite history.
    client.put("/api/vocabulary", json={"terms": ["Autre"]})
    detail = poll_completion(client, response.json()["id"])
    assert received == [["Kowalczyk", "anthropic", "Claude Code"]]
    assert detail["vocabulary"] == ["Kowalczyk", "anthropic"]
    assert detail["vocabulary_ignored"] == ["Claude Code"]
    assert client.delete(f"/api/transcriptions/{detail['id']}").status_code == 200


def test_youtube_import_stores_vocabulary(app_client) -> None:
    client, app = app_client
    app.state.runner.submit = lambda _id: None
    response = client.post(
        "/api/transcriptions/youtube",
        json={"url": "https://youtu.be/jNQXAC9IVRw", "vocabulary": ["Jawed Karim"]},
    )
    assert response.status_code == 202, response.text
    detail = client.get(f"/api/transcriptions/{response.json()['id']}").json()
    assert detail["vocabulary"] == ["Jawed Karim"]


def test_old_database_still_works(tmp_path: Path, sample_video: Path, poll_completion) -> None:
    path = tmp_path / "ancienne.db"
    with sqlite3.connect(path) as db:
        db.executescript(OLD_SCHEMA)
    db.close()
    settings = Settings(
        _env_file=None, data_dir=tmp_path, media_dir="", database_url=f"sqlite:///{path}",
        log_json=False, log_level="WARNING",
    )
    for _restart in range(2):
        with TestClient(create_app(settings)) as client:
            detail = client.get("/api/transcriptions/ancienne").json()
            assert detail["transcript_text"] == "Bonjour."
            assert detail["vocabulary"] == []
            terms = client.get("/api/vocabulary").json()["terms"]
            assert terms == (["Anthropic"] if _restart else [])
            client.put("/api/vocabulary", json={"terms": ["Anthropic"]})
    with TestClient(create_app(settings)) as client:
        client.app.state.engine.transcribe = lambda _audio, vocabulary, **_options: (
            TranscriptionResult(
                segments=[SegmentResult(0.0, 1.0, "Salut.")], language="fr", vocabulary=vocabulary
            )
        )
        created = client.post(
            "/api/transcriptions/upload",
            files={"file": ("a.mp4", sample_video.read_bytes(), "video/mp4")},
        ).json()
        assert poll_completion(client, created["id"])["vocabulary"] == ["Anthropic"]
        assert client.delete("/api/transcriptions/ancienne").status_code == 200
