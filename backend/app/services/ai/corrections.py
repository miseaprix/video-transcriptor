"""Terms corrected by the user in the report, the actions and the decisions.

They are kept apart and applied when the text is shown: what the model wrote does not change, so
a correction survives a new generation, can be undone, and leaves the rules on the words alone.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator
from typing import Any

from .transcript import normalise

# Longest result of a replacement: a chain of corrections may multiply a text.
MAX_TEXT_CHARS = 50_000


def clean_term(value: str) -> str:
    printable = "".join(char if char.isprintable() else " " for char in value)
    return unicodedata.normalize("NFC", " ".join(printable.split()))


def _fold(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").split())


def _whole(term: str) -> str:
    """Whole words, with any space and any apostrophe: not « rendu » in « compte-rendu »."""
    words = r"\s+".join(re.escape(word) for word in term.split())
    words = re.sub("['’]", "['’]", words)
    return rf"(?<!\w)(?<!\w[-.]){words}(?!\w)(?![-.]\w)"


class Correction:
    def __init__(self, old: str, new: str) -> None:
        self.old, self.new = old, new
        self.same_word = _fold(old) == _fold(new)  # only the case changes
        pattern = _whole(old)
        if re.search(pattern, new, re.IGNORECASE):
            # « Martin » → « Jean Martin » must leave « Jean Martin » as it is.
            pattern = f"{_whole(new)}|{pattern}"
        self._pattern = re.compile(pattern, re.IGNORECASE)

    def _replacement(self, found: str) -> str:
        if self.same_word:
            return self.new
        if _fold(found) == _fold(self.new):
            return found
        if found != self.old and found[0].isupper() and self.new.islower():
            return self.new[0].upper() + self.new[1:]  # beginning of a sentence
        return self.new

    def replace(self, text: str) -> tuple[str, int]:
        """The corrected text and the number of replacements."""
        count = 0

        def fix(match: re.Match[str]) -> str:
            nonlocal count
            result = self._replacement(match[0])
            count += result != match[0]
            return result

        result = self._pattern.sub(fix, unicodedata.normalize("NFC", text))
        return (result, count) if count and len(result) <= MAX_TEXT_CHARS else (text, 0)


class Corrections:
    """Those of a transcription, in the order they were made."""

    def __init__(self, terms: Iterable[tuple[str, str]], names: Iterable[str] = ()) -> None:
        self._all = [Correction(old, new) for old, new in terms]
        self._names = {normalise(name) for name in names}

    def text(self, text: str) -> str:
        for correction in self._all:
            text, _count = correction.replace(text)
        return text

    def content(self, value: Any) -> Any:
        """Every text of a JSON document."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.content(item) for item in value]
        if isinstance(value, dict):
            return {key: self.content(item) for key, item in value.items()}
        return value

    def is_voice(self, name: str) -> bool:
        return normalise(name) in self._names

    def owner(self, owner: str) -> str:
        """Names of voices are typed by the user, in their own place: they stay as they are."""
        return ", ".join(
            name if self.is_voice(name) else self.text(name) for name in split_owners(owner)
        )

    def stored(self, shown: str, previous: str, limit: int) -> str:
        """What to keep of a text edited as it was shown, corrections included.

        The original terms come back where possible: undoing a correction then also works here,
        and the proposed owner still finds the words of the transcript.
        """
        used, text = [], previous
        for correction in self._all:
            text, count = correction.replace(text)
            if count:
                used.append(correction)
        if shown == text:
            return previous
        original = shown
        for correction in reversed(used):
            original, _count = Correction(correction.new, correction.old).replace(original)
        return original if len(original) <= limit and self.text(original) == shown else shown


def split_owners(owner: str) -> list[str]:
    """Several people are separated by commas in the same field."""
    return [name for part in owner.split(",") if (name := part.strip())]


def texts(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from texts(item)


def other_number(term: str) -> list[str]:
    """Simple plurals, or the singular. Only to warn: they are other words, never replaced."""
    if term[-1] in "sxSX":
        return [term[:-1]] if len(term) > 2 else []
    return [f"{term}s", f"{term}x"] if term[-1].isalpha() else []
