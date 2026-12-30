"""Sentence-friendly cues built from word timestamps."""

from __future__ import annotations

import random

from app.services.engines import SegmentResult
from app.services.media import build_srt
from app.services.segmentation import MAX_CHARS, MAX_DURATION, split_into_cues


def spoken(text: str, start: float = 0.0, step: float = 0.3) -> SegmentResult:
    words = [
        {"word": f" {word}", "start": start + i * step, "end": start + (i + 1) * step - 0.02}
        for i, word in enumerate(text.split())
    ]
    return SegmentResult(start, words[-1]["end"], text, words)


def words_of(segments: list[SegmentResult]) -> list[str]:
    return [word for segment in segments for word in segment.text.split()]


def test_sentences_cut_by_whisper_are_joined_again() -> None:
    first = spoken("Le premier problème est simple. Tu dictes chaque étape à")
    second = spoken("Claude sans raison. Il sait déjà travailler tout seul.", first.end + 0.02)
    assert [cue.text for cue in split_into_cues([first, second])] == [
        "Le premier problème est simple.",
        "Tu dictes chaque étape à Claude sans raison.",
        "Il sait déjà travailler tout seul.",
    ]


def test_long_sentence_prefers_a_comma() -> None:
    text = (
        "Quand nous avons relu le compte rendu de la réunion, nous avons trouvé plusieurs "
        "décisions importantes à confirmer"
    )
    cues = split_into_cues([spoken(text, step=0.25)])
    assert cues[0].text.endswith("réunion,")
    assert words_of(cues) == text.split()


def test_abbreviation_number_and_spaced_punctuation() -> None:
    text = "Nous avons demandé à M. Martin la version 5.2 du document hier matin. Est-il vraiment prêt ?"
    cues = split_into_cues([spoken(text)])
    assert [cue.text for cue in cues][-1] == "Est-il vraiment prêt ?"
    assert not any(cue.text.endswith(("M.", "5.")) for cue in cues)


def test_word_pieces_are_never_separated() -> None:
    segment = spoken("mot " * 30)
    segment.words[14]["word"] = " aujourd"
    segment.words[15]["word"] = "'hui"
    segment.text = "".join(word["word"] for word in segment.words).strip()
    cues = split_into_cues([segment])
    assert "aujourd'hui" in words_of(cues)


def test_segments_without_usable_words_are_unchanged() -> None:
    missing = SegmentResult(10.0, 12.0, "Sans aucun mot horodaté")
    partial = SegmentResult(12.0, 14.0, "Bonjour à tous", [{"word": "Bonjour", "start": 12, "end": 13}])
    spoken_after = spoken("Une phrase normale.", 14.0)
    cues = split_into_cues([spoken("Une phrase avant."), missing, partial, spoken_after])
    assert cues[1:3] == [missing, partial]
    assert [cue.text for cue in cues][::3] == ["Une phrase avant.", "Une phrase normale."]
    assert split_into_cues([]) == []


def test_long_pause_always_cuts_and_short_cue_is_extended() -> None:
    cues = split_into_cues([spoken("Oui."), spoken("Nous pouvons commencer maintenant.", 5.0)])
    assert [cue.text for cue in cues] == ["Oui.", "Nous pouvons commencer maintenant."]
    assert cues[0].end == 1.0


def test_text_without_spaces_stays_divisible() -> None:
    words = [{"word": "字", "start": i * 0.2, "end": i * 0.2 + 0.2} for i in range(200)]
    cues = split_into_cues([SegmentResult(0, 40, "字" * 200, words)])
    assert "".join(cue.text.replace(" ", "") for cue in cues) == "字" * 200
    assert all(len(cue.text) <= MAX_CHARS for cue in cues)


def test_no_word_lost_and_limits_on_random_speech() -> None:
    rng = random.Random(7)
    for _ in range(150):
        segments, clock = [], 0.0
        for _ in range(rng.randint(1, 8)):
            text = " ".join(
                "a" * rng.randint(1, 12) + rng.choice(["", "", "", ",", ".", " ?"])
                for _ in range(rng.randint(1, 40))
            )
            segments.append(spoken(text, clock, rng.choice([0.1, 0.3, 0.8])))
            clock = segments[-1].end + rng.choice([0, 0, 0.5, 3])
        cues = split_into_cues(segments)
        assert words_of(cues) == words_of(segments)
        assert [w for cue in cues for w in cue.words] == [w for s in segments for w in s.words]
        assert all(len(cue.text) <= MAX_CHARS for cue in cues)
        assert all(cue.end - cue.start <= MAX_DURATION + 0.01 for cue in cues)
        assert all(a.end <= b.start + 1e-9 for a, b in zip(cues, cues[1:], strict=False))


def test_srt_uses_two_balanced_lines() -> None:
    text = "Il est capable de décider ça tout seul en fonction de la tâche demandée."
    lines = build_srt([SegmentResult(0, 4, text)]).splitlines()[2:]
    assert len(lines) == 2
    assert all(len(line) <= 42 for line in lines)
    assert " ".join(lines) == text
