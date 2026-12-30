"""Who says what: from voice turns to named passages, without ever changing a segment."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import accumulate
from typing import Any

from ..errors import AppError
from ..models import Segment, TranscriptionVoices

UNKNOWN = 0
UNKNOWN_LABEL = "Intervenant inconnu"
FIRST_MANUAL = 1000  # people named by the user without any voice
MAX_NAME = 80

MAX_GAP = 2.0  # a word further than this from any turn has no known speaker
SHORT_VOICE = 60.0
EXTRACTS = 3
EXTRACT_SECONDS = 8.0

_RESERVED_RE = re.compile(r"intervenant \d+")


def key_of(name: str) -> str:
    """Names are the same person whatever the case and the spaces."""
    return " ".join(name.split()).casefold()


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


def words_of(segment: Segment) -> list[Word]:
    """Words of a segment, or the whole segment as one when they do not cover its text."""
    words = segment.words or []
    joined = "".join(str(word.get("word", "")) for word in words)
    if words and " ".join(joined.split()) == " ".join(segment.text.split()):
        return [Word(str(w["word"]), float(w["start"]), float(w["end"])) for w in words]
    return [Word(segment.text, segment.start_seconds, segment.end_seconds)]


def attribute(segments: list[list[Word]], turns: list[list[float]]) -> list[list[int]]:
    """Voice of each word: the turn it overlaps most, else the nearest one."""
    turns = sorted(turns)
    starts = [turn[0] for turn in turns]
    # Latest end so far: where to stop looking back, since turns may overlap.
    reach = list(accumulate((turn[1] for turn in turns), max))

    def voice_at(word: Word) -> int:
        best, found = (0.0, -MAX_GAP), UNKNOWN
        position = bisect_left(starts, word.end + MAX_GAP)
        while position and reach[position - 1] >= word.start - MAX_GAP:
            position -= 1
            start, end, voice = turns[position]
            shared = min(end, word.end) - max(start, word.start)
            score = (max(shared, 0.0), min(shared, 0.0))
            if score > best:
                best, found = score, int(voice)
        return found

    result = []
    for words in segments:
        voices = [voice_at(word) for word in words]
        # A single word given to someone else inside a sentence is a boundary error.
        for i in range(1, len(voices) - 1):
            if voices[i] != voices[i - 1] and voices[i] != voices[i + 1]:
                voices[i] = voices[i - 1]
        if len(voices) > 2:
            if voices[0] != voices[1]:
                voices[0] = voices[1]
            if voices[-1] != voices[-2]:
                voices[-1] = voices[-2]
        # "c" + "'est", "réunion" + " ?": never a change of speaker inside a word.
        for i in range(1, len(words)):
            text = words[i].text
            if not any(c.isalnum() for c in text) or not (text[0].isspace() or text[0].isalnum()):
                voices[i] = voices[i - 1]
        result.append(voices)
    return result


# ----------------------------------------------------------------------
# People
# ----------------------------------------------------------------------
def root(row: TranscriptionVoices, person: int) -> int:
    """The person a voice belongs to, once "same person as" links are followed."""
    while (following := row.merged.get(str(person))) is not None:
        person = following
    return person


def members(row: TranscriptionVoices) -> dict[int, list[int]]:
    """Each person with everything merged into it, itself included."""
    ids = {int(turn[2]) for turn in row.turns} | {int(i) for i in row.names}
    ids |= {int(i) for i in row.merged} | set(row.merged.values())
    ids |= {int(item[3]) for item in row.corrections}
    groups: dict[int, list[int]] = defaultdict(list)
    for person in sorted(ids - {UNKNOWN}):
        groups[root(row, person)].append(person)
    return groups


def label(row: TranscriptionVoices, person: int, group: list[int] | None = None) -> str:
    if person == UNKNOWN:
        return UNKNOWN_LABEL
    return row.names.get(str(person)) or f"Intervenant {min(group or members(row)[person])}"


def labels(row: TranscriptionVoices) -> dict[int, str]:
    return {person: label(row, person, group) for person, group in members(row).items()}


def find(row: TranscriptionVoices, name: str) -> int | None:
    """The person already shown under this name."""
    wanted = key_of(name)
    if wanted == key_of(UNKNOWN_LABEL):
        return UNKNOWN
    return next((p for p, known in labels(row).items() if key_of(known) == wanted), None)


def require_person(row: TranscriptionVoices, person: int) -> int:
    if person == UNKNOWN or person not in {i for group in members(row).values() for i in group}:
        raise AppError("Cette voix est introuvable.", status_code=404, code="not_found")
    return person


def _check_new_name(name: str) -> None:
    if _RESERVED_RE.fullmatch(key_of(name)):
        raise AppError(
            "« Intervenant » suivi d'un numéro est réservé aux voix sans nom. "
            "Choisissez un autre nom.",
            status_code=422,
            code="reserved_name",
        )


def prune(row: TranscriptionVoices) -> None:
    """Forget people added by hand who are not used any more."""
    # A doubt is over once its voice has a name.
    row.doubts = {k: v for k, v in row.doubts.items() if str(root(row, int(k))) not in row.names}
    used = {int(turn[2]) for turn in row.turns} | {int(item[3]) for item in row.corrections}
    used |= {person for several in row.doubts.values() for person in several}
    for person in list(used):
        while (person := row.merged.get(str(person), UNKNOWN)) != UNKNOWN:
            used.add(person)
    row.names = {k: v for k, v in row.names.items() if int(k) in used}
    row.merged = {k: v for k, v in row.merged.items() if int(k) in used}


def rename(row: TranscriptionVoices, person: int, name: str, merge: bool) -> None:
    """Name a person everywhere. The name of someone else means they are the same person."""
    person = root(row, person)
    if not name:
        if person >= FIRST_MANUAL:
            raise AppError(
                "Cette personne a été ajoutée à la main : il lui faut un nom.",
                status_code=422,
                code="name_required",
            )
        row.names = {k: v for k, v in row.names.items() if k != str(person)}
        return
    other = find(row, name)
    if other == UNKNOWN:
        raise AppError(
            "Pour une voix inconnue, laissez le nom vide.", status_code=422, code="reserved_name"
        )
    if other is None or other == person:
        if key_of(name) != key_of(label(row, person)):
            _check_new_name(name)
        elif str(person) not in row.names:
            return  # its own default label is not a name
        row.names = {**row.names, str(person): name}
        prune(row)
        return
    if not merge:
        raise AppError(
            "Ce nom est déjà celui d'une autre voix. Les deux voix deviendront la même personne.",
            status_code=409,
            code="voices_same_name",
            extra={"name": label(row, other)},
        )
    link(row, person, other)


def link(row: TranscriptionVoices, person: int, other: int) -> None:
    """Make two people one. Their names stay stored, so that undoing restores them."""
    person, other = root(row, person), root(row, other)
    if person == other:
        raise AppError(
            "Ces deux voix sont déjà la même personne.", status_code=409, code="voices_same_person"
        )
    # The name wins over "Intervenant N", whatever the order of the choice.
    if str(person) in row.names and str(other) not in row.names:
        person, other = other, person
    row.merged = {**row.merged, str(person): other}
    prune(row)


def unlink(row: TranscriptionVoices, person: int) -> None:
    if str(person) not in row.merged:
        raise AppError(
            "Cette voix n'est réunie avec aucune autre.", status_code=409, code="voices_not_merged"
        )
    row.merged = {k: v for k, v in row.merged.items() if k != str(person)}
    # The other one may have received the same name meanwhile: one name, one person.
    name = row.names.get(str(person))
    others = {key_of(known) for p, known in labels(row).items() if p != person}
    if name and key_of(name) in others and person < FIRST_MANUAL:
        row.names = {k: v for k, v in row.names.items() if k != str(person)}
    prune(row)


# ----------------------------------------------------------------------
# Passages
# ----------------------------------------------------------------------
def _cut(corrections: list[list[Any]], segment: int, first: int, last: int) -> list[list[Any]]:
    """The corrections without this range of words; what sticks out of it is kept."""
    kept: list[list[Any]] = []
    for item in corrections:
        where, start, end, *rest = item
        if where != segment or end < first or start > last:
            kept.append(item)
            continue
        if start < first:
            kept.append([where, start, first - 1, *rest])
        if end > last:
            kept.append([where, last + 1, end, *rest])
    return kept


def correct(
    row: TranscriptionVoices, segment: int, first: int, last: int, name: str | None
) -> None:
    """Give a passage, and nothing else, to a person. None: back to the automatic choice."""
    corrections = _cut(row.corrections, segment, first, last)
    if name is not None:
        person = find(row, name)
        if person is None:
            _check_new_name(name)
            person = max(FIRST_MANUAL - 1, *(int(i) for i in row.names), *row.merged.values(), 0) + 1
            row.names = {**row.names, str(person): name}
        corrections.append([segment, first, last, person, not row.turns])
    row.corrections = corrections
    prune(row)


def passages(
    row: TranscriptionVoices, segments: dict[int, list[Word]]
) -> dict[int, list[dict[str, Any]]]:
    """Lines to show for each segment: one per change of person."""
    found = dict(zip(segments, attribute(list(segments.values()), row.turns), strict=True))
    corrections: dict[int, list[list[Any]]] = defaultdict(list)
    for item in row.corrections:
        corrections[item[0]].append(item)
    people = {i: root(row, i) for voices in found.values() for i in voices}
    result: dict[int, list[dict[str, Any]]] = {}
    for index, words in segments.items():
        voices = [people[voice] for voice in found[index]]
        shown = [(voice, False) for voice in voices]
        for _segment, first, last, person, _before in corrections.get(index, []):
            for position in range(first, min(last + 1, len(words))):
                shown[position] = (root(row, person), True)
        lines: list[dict[str, Any]] = []
        for position, (person, corrected) in enumerate(shown):
            previous = lines[-1] if lines else None
            if previous and (previous["person"], previous["corrected"]) == (person, corrected):
                previous["last"] = position
                continue
            lines.append(
                {
                    "first": position,
                    "last": position,
                    "person": person,
                    # What the audio says, for "every passage of this voice".
                    "voice": voices[position],
                    "corrected": corrected,
                    "start": words[position].start,
                }
            )
        for line in lines:
            text = "".join(word.text for word in words[line["first"] : line["last"] + 1])
            line["text"] = " ".join(text.split())
        result[index] = lines
    return result


def named_turns(
    row: TranscriptionVoices, segments: dict[int, list[Word]]
) -> dict[int, tuple[tuple[str, str], ...]]:
    """(name, text) of each speaker of each segment. Empty while nobody is named."""
    if not row.names:
        return {}
    return {
        index: tuple((row.names.get(str(line["person"]), ""), line["text"]) for line in lines)
        for index, lines in passages(row, segments).items()
    }


def labelled_turns(
    row: TranscriptionVoices | None, segments: dict[int, list[Word]]
) -> dict[int, list[tuple[str, str]]]:
    """Like `named_turns`, for the reader: unnamed voices too. Empty without any voice."""
    if row is None or not (row.turns or row.corrections):
        return {}
    shown = labels(row)
    return {
        index: [(shown.get(line["person"], UNKNOWN_LABEL), line["text"]) for line in lines]
        for index, lines in passages(row, segments).items()
    }


def speaker_text(turns: dict[int, list[tuple[str, str]]]) -> str:
    """One block per speaker, with the lines of the usual text export."""
    blocks: list[str] = []
    last = None
    for lines in turns.values():
        for name, text in lines:
            if not text:
                continue
            blocks.append(text if name == last else f"\n{name} :\n{text}")
            last = name
    return "\n".join(blocks).strip()


# ----------------------------------------------------------------------
# New separation
# ----------------------------------------------------------------------
def replace_turns(
    row: TranscriptionVoices, turns: list[list[float]], segments: dict[int, list[Word]]
) -> None:
    """Store a new separation and give the new voices the names the user already typed.

    Names follow the passages they were shown on. When several could fit a voice, nothing
    is decided: it stays unnamed and the candidates are kept in `doubts`.
    """
    before = passages(row, segments)
    named = {person for person in members(row) if str(person) in row.names}
    # Voice numbers change with each separation: the names move to people of their own.
    free = max(FIRST_MANUAL - 1, *named, 0) + 1
    moved: dict[int, int] = {UNKNOWN: UNKNOWN}
    for person in sorted(named):
        moved[person] = person if person >= FIRST_MANUAL else free
        free += person < FIRST_MANUAL
    corrections = [
        [segment, first, last, moved[person], early]
        for segment, first, last, old, early in row.corrections
        if (person := root(row, old)) in moved
    ]
    names = {str(moved[person]): row.names[str(person)] for person in named}

    total: Counter[int] = Counter()
    shared: dict[int, Counter[int]] = defaultdict(Counter)
    seeds: dict[int, set[int]] = defaultdict(set)
    found = dict(zip(segments, attribute(list(segments.values()), turns), strict=True))
    for index, words in segments.items():
        for line in before[index]:
            for position in range(line["first"], line["last"] + 1):
                seconds = max(words[position].end - words[position].start, 0.01)
                total[found[index][position]] += seconds
                if line["person"] in named:
                    shared[found[index][position]][moved[line["person"]]] += seconds
    for segment, first, last, person, early in corrections:
        if early and person != UNKNOWN and segment in segments:
            inside: Counter[int] = Counter()
            for word, voice in list(zip(segments[segment], found[segment], strict=True))[
                first : last + 1
            ]:
                inside[voice] += max(word.end - word.start, 0.01)
            if inside:
                seeds[inside.most_common(1)[0][0]].add(person)

    merged: dict[str, int] = {}
    doubts: dict[str, list[int]] = {}
    for voice in sorted({int(turn[2]) for turn in turns}):
        shares = {person: s / total[voice] for person, s in shared[voice].items()}
        # A voice the user named keeps its name; else the passages named before any separation.
        candidates = {p for p, share in shares.items() if row.turns and share >= 0.7}
        candidates = candidates or seeds[voice]
        possible = {person for person, share in shares.items() if share >= 0.2}
        if len(candidates) == 1:
            merged[str(voice)] = candidates.pop()
        elif candidates or possible:
            doubts[str(voice)] = sorted(candidates or possible)
    row.turns, row.names, row.merged = turns, names, merged
    row.corrections, row.doubts = corrections, doubts
    prune(row)


# ----------------------------------------------------------------------
# What the interface shows
# ----------------------------------------------------------------------
def _extracts(turns: list[list[float]], voice: int) -> list[list[float]]:
    """The longest moments where this voice speaks alone, in order."""
    longest = sorted((turn for turn in turns if turn[2] == voice), key=lambda t: t[0] - t[1])
    alone: list[list[float]] = []
    for turn in longest:
        if not any(v != voice and s < turn[1] and e > turn[0] for s, e, v in turns):
            alone.append(turn)
            if len(alone) == EXTRACTS:
                break
    chosen = alone or longest[:1]
    return sorted([start, min(end, start + EXTRACT_SECONDS)] for start, end, _ in chosen)


def people_out(row: TranscriptionVoices) -> list[dict[str, Any]]:
    speech: dict[int, list[list[float]]] = defaultdict(list)
    for turn in row.turns:
        speech[int(turn[2])].append(turn)

    def voice_out(person: int) -> dict[str, Any]:
        turns = speech[person]
        return {
            "id": person,
            "label": row.names.get(str(person)) or f"Intervenant {person}",
            "seconds": round(sum(end - start for start, end, _ in turns), 1),
            "start": turns[0][0] if turns else None,
            "extracts": _extracts(row.turns, person),
            # Merged into someone: can be taken back.
            "linked": str(person) in row.merged,
        }

    result = []
    for person, group in members(row).items():
        voices = [voice_out(i) for i in group if speech[i] or str(i) in row.merged]
        seconds = round(sum(voice["seconds"] for voice in voices), 1)
        named = str(person) in row.names
        doubts = {p for i in group for p in row.doubts.get(str(i), [])}
        result.append(
            {
                "id": person,
                "label": label(row, person, group),
                "named": named,
                "seconds": seconds,
                "short": bool(voices) and seconds < SHORT_VOICE,
                "voices": voices,
                "doubts": sorted({label(row, root(row, p)) for p in doubts}),
            }
        )
    return sorted(result, key=lambda person: -person["seconds"])


def segment_words(segments: Iterable[Segment]) -> dict[int, list[Word]]:
    return {segment.index: words_of(segment) for segment in segments}
