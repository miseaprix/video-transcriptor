"""Re-cut Whisper segments into sentence-friendly subtitle cues."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .engines import SegmentResult

MAX_CHARS = 84  # two lines of 42 characters
MAX_DURATION = 7.0
MIN_DURATION = 1.0
SHORT_CHARS = 20
LONG_PAUSE = 1.5  # always cut
PAUSE = 0.35  # a natural place to cut
MAX_GLUED_CHARS = 30

_CLOSING = "\"'”’»)]}"
_SENTENCE_END = (".", "!", "?", "…", "。", "！", "？")
_CLAUSE_END = (",", ";", ":", "，", "、", "；", "：")
_ABBREVIATION_RE = re.compile(r"(?:[A-ZÀ-Ý]|M|MM|Mme|Mlle|Dr|Pr|St|Mr|Mrs|Ms|vs|cf|ex)\.")
_OPENING_RE = re.compile(r"[\s«“\"'(\[{¿¡]+")


@dataclass
class _Unit:
    """Words which must stay together, with the text they add to a cue."""

    text: str
    start: float
    end: float
    words: list[dict[str, Any]]
    last_of_segment: bool = False

    @property
    def cut_cost(self) -> float:
        """Cost of ending a cue after this unit, pauses excluded."""
        text = self.text.strip().rstrip(_CLOSING + " ")
        if text.endswith(_SENTENCE_END) and not _ABBREVIATION_RE.fullmatch(text):
            return 0.0
        if text.endswith(_CLAUSE_END):
            return 4.0
        cost = 7.0 if self.last_of_segment else 10.0
        # Short words ("de", "à", "the") mostly introduce the next one.
        return cost + 3.0 if len(text) <= 3 else cost


def _normalise(text: str) -> str:
    return " ".join(text.split())


def _units(segment: SegmentResult) -> list[_Unit] | None:
    """Units of a segment, or None when its words do not cover its text."""
    words = segment.words or []
    if not words or _normalise("".join(w["word"] for w in words)) != _normalise(segment.text):
        return None
    units: list[_Unit] = []
    for word in words:
        text = word["word"]
        previous = units[-1] if units else None
        # "aujourd" + "'hui", "Claude" + " ?", "«" + " bonjour": one unit each. The
        # length bound keeps languages written without spaces divisible.
        glued = previous is not None and (
            not any(char.isalnum() for char in text)
            and not _OPENING_RE.fullmatch(text)
            or _OPENING_RE.fullmatch(previous.text) is not None
            or not text[:1].isspace()
            and len(previous.text) + len(text) <= MAX_GLUED_CHARS
        )
        if glued:
            previous.text += text
            previous.end = max(previous.end, word["end"])
            previous.words.append(word)
        else:
            units.append(_Unit(text, word["start"], max(word["start"], word["end"]), [word]))
    if not units[0].text[:1].isspace():
        units[0].text = f" {units[0].text}"
    units[-1].last_of_segment = True
    return units


def _partition(units: list[_Unit]) -> list[list[_Unit]]:
    """Split units into cues at the lowest total cost (dynamic programming)."""
    count = len(units)
    cut_costs = [unit.cut_cost for unit in units]
    best = [0.0] + [float("inf")] * count
    origin = [0] * (count + 1)
    for end in range(1, count + 1):
        last = units[end - 1]
        if end == count:
            cut = 0.0
        else:
            pause = units[end].start - last.end
            cut = min(cut_costs[end - 1], 3.0 if pause >= PAUSE else float("inf"))
        length = 0
        sentences_inside = 0
        for start in range(end - 1, -1, -1):
            length += len(units[start].text)
            duration = last.end - units[start].start
            if start < end - 1:
                if length - 1 > MAX_CHARS or duration > MAX_DURATION:
                    break
                sentences_inside += cut_costs[start] == 0
            cost = best[start] + 1.0 + cut + 3.0 * sentences_inside
            # Squared slack balances the cues of a long sentence.
            cost += 3.0 * max(0.0, 1 - length / MAX_CHARS) ** 2
            if length < SHORT_CHARS or duration < MIN_DURATION:
                cost += 4.0
            if cost < best[end]:
                best[end], origin[end] = cost, start
    cues: list[list[_Unit]] = []
    end = count
    while end:
        cues.append(units[origin[end] : end])
        end = origin[end]
    return cues[::-1]


def _to_segment(cue: list[_Unit]) -> SegmentResult:
    return SegmentResult(
        start=cue[0].start,
        end=max(unit.end for unit in cue),
        text=_normalise("".join(unit.text for unit in cue)),
        words=[word for unit in cue for word in unit.words],
    )


def split_into_cues(segments: list[SegmentResult]) -> list[SegmentResult]:
    """Cut at sentence ends, then clauses and pauses, within subtitle limits.

    Every word is kept once and in order. A segment without usable word
    timestamps is returned unchanged.
    """
    cues: list[SegmentResult] = []
    run: list[_Unit] = []

    def flush() -> None:
        cues.extend(_to_segment(cue) for cue in _partition(run))
        run.clear()

    for segment in segments:
        units = _units(segment)
        if units is None:
            flush()
            cues.append(segment)
            continue
        for unit in units:
            if run and unit.start - run[-1].end >= LONG_PAUSE:
                flush()
            run.append(unit)
    flush()

    # Keep very short cues on screen a little longer, without any overlap.
    for index, cue in enumerate(cues):
        following = cues[index + 1].start if index + 1 < len(cues) else float("inf")
        if cue.words and cue.end - cue.start < MIN_DURATION:
            cue.end = cue.start + MIN_DURATION
        if cue.words and cue.start < following < cue.end:
            cue.end = following
    return cues
