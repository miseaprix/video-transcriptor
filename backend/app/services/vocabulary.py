"""Custom vocabulary: names and technical terms hinted to Whisper."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from ..database import session_scope
from ..errors import AppError
from ..models import AppSetting

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

DEFAULT_VOCABULARY_KEY = "default_vocabulary"
MAX_TERMS = 100
MAX_TERM_LENGTH = 80
# Whisper keeps at most n_text_ctx // 2 - 1 prompt tokens (448 // 2 - 1). Beyond it,
# mlx-whisper silently drops the beginning and faster-whisper the end.
MAX_PROMPT_TOKENS = 223

_SEPARATORS_RE = re.compile(r"[,;\r\n]+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WORD_RE = re.compile(r"\w+")


def clean_terms(raw: Iterable[str]) -> list[str]:
    """Split, trim and deduplicate terms, keeping the first spelling of each."""
    terms: dict[str, str] = {}
    for entry in raw:
        for part in _SEPARATORS_RE.split(entry):
            term = " ".join(_CONTROL_RE.sub(" ", part).split())
            if not _WORD_RE.search(term):
                continue
            if len(term) > MAX_TERM_LENGTH:
                raise AppError(
                    f"Un terme du vocabulaire dépasse {MAX_TERM_LENGTH} caractères.",
                    status_code=422,
                    code="invalid_vocabulary",
                )
            terms.setdefault(term.casefold(), term)
    if len(terms) > MAX_TERMS:
        raise AppError(
            f"Le vocabulaire est limité à {MAX_TERMS} termes.",
            status_code=422,
            code="invalid_vocabulary",
        )
    return list(terms.values())


def load_default_terms(db: Session) -> list[str]:
    setting = db.get(AppSetting, DEFAULT_VOCABULARY_KEY)
    return list(setting.value) if setting else []


def save_default_terms(session_factory: sessionmaker[Session], raw: Iterable[str]) -> list[str]:
    terms = clean_terms(raw)
    with session_scope(session_factory) as db:
        db.merge(AppSetting(key=DEFAULT_VOCABULARY_KEY, value=terms))
    return terms


def terms_for_import(session_factory: sessionmaker[Session], extra: Iterable[str]) -> list[str]:
    """Terms of one import. Its own come first: they survive a truncation."""
    extra_terms = clean_terms(extra)
    with session_scope(session_factory) as db:
        return clean_terms([*extra_terms, *load_default_terms(db)])


def build_prompt(terms: list[str]) -> str | None:
    # A bare list is language neutral; the final period encourages punctuation.
    return f"{', '.join(terms)}." if terms else None


def fit_terms(terms: list[str], count_tokens: Callable[[str], int]) -> list[str]:
    """Longest prefix of the list which Whisper reads entirely."""
    kept = list(terms)
    while kept and count_tokens(f" {build_prompt(kept)}") > MAX_PROMPT_TOKENS:
        kept.pop()
    return kept


def is_vocabulary_echo(text: str, terms: list[str]) -> bool:
    """Whether the text contains nothing but words of the vocabulary."""
    words = set(_WORD_RE.findall(text.casefold()))
    return bool(words) and words <= set(_WORD_RE.findall(" ".join(terms).casefold()))


def prompt_every_window(decode: Callable[..., Any], terms: list[str]) -> Callable[..., Any]:
    """Wrap mlx-whisper's ``model.decode`` so each 30 s window sees the vocabulary.

    ``initial_prompt`` only reaches the first window when previous text is not
    carried over, and mlx-whisper has no equivalent of faster-whisper's
    ``hotwords``. On a window without speech, Whisper may recite its prompt: a
    result made only of vocabulary is therefore decoded again without it.
    """
    from dataclasses import replace

    prompt = build_prompt(terms)

    def wrapped(mel: Any, options: Any) -> Any:
        result = decode(mel, replace(options, prompt=prompt))
        if is_vocabulary_echo(result.text, terms):
            return decode(mel, replace(options, prompt=None))
        return result

    return wrapped
