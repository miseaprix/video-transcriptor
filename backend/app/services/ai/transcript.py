"""Numbered transcript lines, split into parts which fit the context of the model."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from sqlalchemy import select

from ...database import session_scope
from ...models import Segment, Transcription, TranscriptionVoices
from ..voices import named_turns, segment_words
from .errors import AiError

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

# Beyond this, small models overlook details even when the text fits the context.
MAX_PART_TOKENS = 6_000
MAX_LINE_CHARS = 2_000
OVERLAP_LINES = 2
# A name is repeated on every line: a long one would take the place of the text.
MAX_SPEAKER_CHARS = 40
UNNAMED = "?"
# The tag which delimits the transcript must not be closed by the transcript itself.
_TAG_RE = re.compile(r"<\s*(/?)\s*(transcription|notes)", re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    """Deliberately pessimistic estimate, without the tokenizer of the model."""
    latin = sum(1 for char in text if ord(char) < 0x250)
    return latin // 3 + (len(text) - latin) + 1


def normalise(text: str) -> str:
    """Lowercase words without accents, to compare a quote with the transcript."""
    stripped = "".join(
        char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char)
    )
    return " ".join(re.findall(r"\w+", stripped.casefold()))


def contains_words(haystack: str, needle: str) -> bool:
    """Whether normalised words appear, whole and in sequence, in a normalised text."""
    return bool(needle) and f" {needle} " in f" {haystack} "


def as_data(text: str) -> str:
    return _TAG_RE.sub(r"‹\1\2", " ".join(text.split()))


def as_speaker(name: str) -> str:
    """A name typed by the user: data, which must not look like a line number or a tag."""
    words = re.sub(r"[\[\]<>:]", " ", name).split()
    return " ".join(words)[:MAX_SPEAKER_CHARS].strip() or UNNAMED


@dataclass(frozen=True)
class Line:
    # Counted from 1, as models do: with a first line [0], they cite [1] for it.
    number: int
    start: float
    end: float
    text: str
    # (name, words) of each speaker, the name empty when unknown; none without named voices.
    turns: tuple[tuple[str, str], ...] = ()

    @property
    def segment(self) -> int:
        """Index of the segment in the database and the interface, counted from 0."""
        return self.number - 1

    def render(self, prefix: str = "") -> str:
        said = " — ".join(f"{as_speaker(name)} : {as_data(text)}" for name, text in self.turns)
        return f"[{prefix}{self.number}] {said or as_data(self.text)}"


@dataclass(frozen=True)
class Transcript:
    title: str
    lines: list[Line]
    _by_number: dict[int, Line] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._by_number.update({line.number: line for line in self.lines})

    def get(self, number: int) -> Line | None:
        return self._by_number.get(number)

    @property
    def voices(self) -> str:
        """Fingerprint of who says what, empty without any named voice."""
        said = [(line.number, line.turns) for line in self.lines if line.turns]
        return hashlib.sha256(json.dumps(said).encode()).hexdigest()[:16] if said else ""

    def speaker(self, name: str | None) -> str | None:
        """The named voice which has this name."""
        wanted = normalise(name or "")
        return next(
            (item for line in self.lines for item, _said in line.turns
             if wanted and normalise(item) == wanted),
            None,
        )  # fmt: skip

    def near(self, number: int, distance: int) -> list[Line]:
        return [line for line in self.lines if abs(line.number - number) <= distance]


def load_transcript(session_factory: sessionmaker[Session], transcription_id: str) -> Transcript:
    with session_scope(session_factory) as db:
        record = db.get(Transcription, transcription_id)
        if record is None:
            raise AiError("Cette transcription n'existe plus.", code="not_found", status_code=404)
        segments = db.scalars(
            select(Segment)
            .where(Segment.transcription_id == transcription_id)
            .order_by(Segment.index)
        ).all()
        voices = db.get(TranscriptionVoices, transcription_id)
        turns = named_turns(voices, segment_words(segments)) if voices else {}
        lines = [
            Line(
                item.index + 1,
                item.start_seconds,
                item.end_seconds,
                item.text.strip(),
                turns.get(item.index, ()),
            )
            for item in segments
            if item.text.strip()
        ]
        return Transcript(title=record.title, lines=lines)


def render(lines: list[Line], prefix: str = "") -> str:
    return "\n".join(line.render(prefix) for line in lines)


def split_lines(lines: list[Line], budget: int) -> list[list[Line]]:
    """Consecutive parts within the token budget. Every line is in at least one part."""
    pieces: list[Line] = []
    # A single line longer than a part (no word timings) keeps its number in each piece.
    size = max(200, min(MAX_LINE_CHARS, budget))
    for line in lines:
        if len(line.text) <= size:
            pieces.append(line)
            continue
        for speaker, rest in line.turns or ((None, line.text),):
            while rest:
                cut = (
                    len(rest)
                    if len(rest) <= size
                    else (rest.rfind(" ", size // 2, size) + 1 or size)
                )
                piece = rest[:cut].strip()
                turns = () if speaker is None else ((speaker, piece),)
                pieces.append(replace(line, text=piece, turns=turns))
                rest = rest[cut:]

    parts: list[list[Line]] = []
    current: list[Line] = []
    used = 0
    for piece in pieces:
        cost = estimate_tokens(piece.render()) + 1
        if current and used + cost > budget:
            parts.append(current)
            # Repeat the last lines so that a sentence across the cut stays readable.
            overlap = current[-OVERLAP_LINES:] if len(current) > 2 * OVERLAP_LINES else []
            overlap_cost = sum(estimate_tokens(item.render()) + 1 for item in overlap)
            if overlap_cost + cost > budget:
                overlap, overlap_cost = [], 0
            current, used = list(overlap), overlap_cost
        current.append(piece)
        used += cost
    if current:
        parts.append(current)
    return parts
