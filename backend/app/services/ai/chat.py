"""Answers about one transcript, with citations checked against its lines."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from ..knowledge import chat_sources
from .client import Message
from .errors import ContextExceeded
from .reading import DATA_RULES, MESSAGE_OVERHEAD_TOKENS, input_budget, read_in_parts
from .reading import transcript_block, with_speakers
from .structured import NUMBER, STRING, LineNumber, arr, generate, obj
from .transcript import Line, Transcript, as_data, estimate_tokens, render

if TYPE_CHECKING:
    from .jobs import JobContext


MAX_QUESTION_CHARS = 4_000
MAX_ANSWER_TOKENS = 2_048
PUBLISH_SECONDS = 0.1
SAVE_SECONDS = 1.0
MAX_NOTES_PER_PART = 12
NOTHING_FOUND = "(Aucun passage de la transcription ne concerne la question.)"

PROMPT = f"""\
Tu réponds en français aux questions d'un utilisateur sur une vidéo.
{DATA_RULES}

Règles de réponse :
- Réponds seulement avec ce que dit la transcription, jamais avec tes connaissances générales.
- Après chaque information, cite le numéro de la ligne qui la prouve, entre crochets, par exemple \
[12] ou [12][15]. N'invente aucun numéro.
- Si la transcription ne contient pas la réponse, commence par [ABSENT], dis-le en une phrase et \
ne devine pas.
- Sois direct et clair. Utilise au besoin des listes à tirets et du **gras**, pas de tableau, \
pas de lien, pas de HTML."""

# Lines are written [L12] here: a service with its own sources numbers them [1], [2]…
OWN_SOURCES_PREFIX = "L"
OWN_SOURCES_PROMPT = f"""\
Tu réponds en français aux questions d'un utilisateur sur une vidéo.
{DATA_RULES}

Règles de réponse :
- La transcription est prioritaire : commence par ce qu'elle dit. Termine chaque phrase qui en \
vient par le numéro de la ligne qui la prouve, entre crochets avec la lettre L, par exemple [L12] \
ou [L12][L15]. N'invente aucun numéro.
- Tu peux ensuite compléter avec tes propres sources ou connaissances, dans des phrases séparées \
qui nomment leur source. N'y mets jamais de numéro de ligne [L…].
- Si tes sources contredisent la transcription, dis-le.
- Si la transcription ne contient pas la réponse, commence par [ABSENT], dis-le en une phrase, \
puis complète si tes sources le permettent. Ne devine pas.
- Sois direct et clair, sans titre ni phrase d'introduction. Utilise au besoin des listes à tirets \
et du **gras**, pas de tableau, pas de lien, pas de HTML."""

# The chat of a folder linked to Open WebUI: its other meetings are the sources.
FOLDER_PROMPT = OWN_SOURCES_PROMPT.replace(
    "tes propres sources ou connaissances, dans des phrases séparées qui nomment leur source",
    "les autres réunions du même dossier qui te sont fournies, dans des phrases séparées qui "
    "nomment la réunion et sa date",
)

SEARCH_PROMPT = f"""\
Tu cherches dans une partie de la transcription d'une vidéo ce qui aide à répondre à une question.
{DATA_RULES}

Contenu attendu :
- passages : les informations utiles pour la question, {MAX_NOTES_PER_PART} au plus, les plus \
utiles d'abord. segment est le numéro de la ligne, text dit en une phrase ce qui y est dit. Liste \
vide si cette partie ne concerne pas la question. Pour une question générale (résumé, thèmes), \
donne les idées principales de la partie."""

_THINKING_RE = re.compile(r"^\s*<think>.*?(</think>|\Z)", re.DOTALL)
_ABSENT_RE = re.compile(r"\[\s*absent\s*\]\s*[:.]?\s*", re.IGNORECASE)
_CITATION_RE = re.compile(
    r"[ \t]*\[\s*(?:(?:lignes?|segments?|l\.)\s*)?(\d+(?:\s*(?:,|;|-|–|et|à)\s*\[?\d+)*)\s*\]",
    re.IGNORECASE,
)
# The beginning of a citation, while the rest has not been received yet.
_OPEN_TAIL_RE = re.compile(r"[ \t]*\[[^\]\n]{0,40}$")


class Passage(BaseModel):
    segment: LineNumber
    text: str = Field(min_length=1, max_length=2_000)


class Search(BaseModel):
    passages: list[Passage]


SEARCH_SCHEMA = obj(passages=arr(obj(segment=NUMBER, text=STRING)))


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str


@dataclass
class Answer:
    content: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    not_found: bool = False
    # Documents of the folder found by Open WebUI: {title, transcription_id, excerpt}.
    sources: list[dict[str, Any]] = field(default_factory=list)


def check_answer(raw: str, transcript: Transcript, allowed: set[int], *, final: bool) -> Answer:
    """Text with only the citations of lines the model was really given.

    The model counts lines from 1; the answer cites segments, counted from 0.
    """
    text = _THINKING_RE.sub("", raw)
    if not final:
        text = _OPEN_TAIL_RE.sub("", text)
    absent = _ABSENT_RE.search(text) is not None
    text = _ABSENT_RE.sub("", text)
    cited: dict[int, Line] = {}

    def keep(match: re.Match[str]) -> str:
        numbers = list(dict.fromkeys(int(number) for number in re.findall(r"\d+", match[1])))
        lines = [line for n in numbers if n in allowed and (line := transcript.get(n))]
        cited.update({line.number: line for line in lines})
        return "".join(f" [{line.segment}]" for line in lines)

    text = _CITATION_RE.sub(keep, text).strip()
    return Answer(
        content=text,
        citations=[
            {"segment": line.segment, "start": line.start, "text": line.text}
            for line in cited.values()
        ],
        not_found=absent,
    )


# In a saved answer, what does not come from the transcript is between these two signs.
OUTSIDE_OPEN, OUTSIDE_CLOSE = "⟦", "⟧"
_OUTSIDE_RE = re.compile(r"⟦([^⟧]*)⟧")
# While an answer is checked, the accepted citations: no model writes these characters.
_PROOF = "\ue000{}\ue001"
_PROOF_RE = re.compile(r"\s*\ue000(\d+)\ue001")
_RESERVED_RE = re.compile("[⟦⟧\ue000\ue001]")
_LINE_CITATION_RE = re.compile(r"[ \t]*\[\s*L\s*\d+(?:\s*(?:,|;|-|–|et|à)\s*L?\s*\d+)*\s*\]", re.IGNORECASE)
_FOREIGN_REFERENCE_RE = re.compile(r"\[\s*\^?(\d[\d\s,;–-]*)\]")
_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
_LIST_MARK_RE = re.compile(r"\s*(?:[-*•]\s+|\d+[.)]\s+|#{1,6}\s+)?")
# A sentence with the citations which follow its final mark. « M. » does not end one.
_SENTENCE_RE = re.compile(
    r"\S.*?(?:(?<!\b[A-Z])[.!?…]+[»\"”’)*_]*(?:\s*\ue000\d+\ue001)*(?=\s|$)|$)"
)


def check_mixed_answer(
    raw: str, transcript: Transcript, allowed: set[int], *, final: bool
) -> Answer:
    """Answer of a model with its own sources: only what cites a line is trusted.

    A sentence counts as transcript up to its last valid citation, and only without any
    reference to something else. All the rest is marked as coming from outside, whether the
    model announced it or not.
    """
    text = _RESERVED_RE.sub("", _THINKING_RE.sub("", raw))
    if not final:
        text = _OPEN_TAIL_RE.sub("", text)
    absent = _ABSENT_RE.search(text) is not None
    text = _ABSENT_RE.sub("", text)

    def proof(match: re.Match[str]) -> str:
        numbers = dict.fromkeys(int(number) for number in re.findall(r"\d+", match[0]))
        return "".join(
            _PROOF.format(n) for n in numbers if n in allowed and transcript.get(n) is not None
        )

    text = _LINE_CITATION_RE.sub(proof, text)
    cited: dict[int, Line] = {}
    lines: list[str] = []
    rows = text.split("\n")
    for position, row in enumerate(rows):
        mark = _LIST_MARK_RE.match(row)
        start = mark.end() if mark else 0
        sentences = _SENTENCE_RE.findall(row[start:])
        if not final and position == len(rows) - 1:
            sentences = sentences[:-1]  # its citation may still be on its way
            if not sentences:
                continue
        pieces: list[tuple[bool, str]] = []
        for sentence in sentences:
            foreign = _FOREIGN_REFERENCE_RE.search(sentence) or _URL_RE.search(sentence)
            proofs = list(_PROOF_RE.finditer(sentence))
            end = proofs[-1].end() if proofs and not foreign else 0
            if end and not re.search(r"\w", sentence[end:]):
                end = len(sentence)
            pieces += [(True, sentence[:end]), (False, sentence[end:].strip())]
        written: list[str] = []
        outside: list[str] = []

        def close(written: list[str] = written, outside: list[str] = outside) -> None:
            if outside:
                written.append(f"{OUTSIDE_OPEN}{' '.join(outside)}{OUTSIDE_CLOSE}")
                outside.clear()

        for proven, piece in pieces:
            if not piece:
                continue
            if not proven:
                piece = _FOREIGN_REFERENCE_RE.sub(r"(réf. externe \1)", _PROOF_RE.sub("", piece))
                outside.append(piece)
                continue
            close()
            for number in map(int, _PROOF_RE.findall(piece)):
                line = transcript.get(number)
                assert line is not None  # checked by proof()
                cited[number] = line
            written.append(
                _PROOF_RE.sub(
                    lambda match: f" [{int(match[1]) - 1}]",
                    piece,
                )
            )
        close()
        lines.append(row[:start] + " ".join(written))
    return Answer(
        content="\n".join(lines).strip(),
        citations=[
            {"segment": line.segment, "start": line.start, "text": line.text}
            for line in cited.values()
        ],
        not_found=absent,
    )


def _as_read(answer: str, prefix: str) -> str:
    """A saved answer, with the line numbers shown to the model.

    What came from outside is only repeated to a model allowed to use it: for the others, it
    would become a fact without a source.
    """
    if prefix:
        answer = _OUTSIDE_RE.sub(r"\1 (hors transcription)", answer)
    elif _OUTSIDE_RE.search(answer):
        kept = (_OUTSIDE_RE.sub("", row).rstrip() for row in answer.split("\n"))
        answer = "\n".join(row for row in kept if re.search(r"[^\W\d]", row))
        answer = answer or "(Réponse tirée d'autres sources.)"
    return re.sub(r"\[(\d+)\]", lambda match: f"[{prefix}{int(match[1]) + 1}]", answer)


def fit_history(
    history: list[Turn], budget: int, prefix: str = ""
) -> tuple[list[Message], int]:
    """Latest exchanges within the budget, and the number of messages left out."""
    kept: list[Message] = []
    for index in range(len(history) - 1, -1, -1):
        turn = history[index]
        cost = estimate_tokens(turn.question) + estimate_tokens(turn.answer) + 20
        if cost > budget:
            return kept, (index + 1) * 2
        budget -= cost
        kept[:0] = [
            {"role": "user", "content": turn.question},
            {"role": "assistant", "content": _as_read(turn.answer, prefix)},
        ]
    return kept, 0


def cited_numbers(messages: list[Message]) -> set[int]:
    return {
        int(number)
        for message in messages
        if message["role"] == "assistant"
        for number in re.findall(r"\[L?(\d+)\]", message["content"])
    }


async def _search(
    ctx: JobContext, transcript: Transcript, question: str, history: list[Message]
) -> list[Passage]:
    """Read the whole transcript, part by part, looking for what concerns the question."""
    recent = "\n".join(f"- {as_data(m['content'])[:500]}" for m in history[-4:])
    request = "\n\n".join(
        [
            *([f"Échanges précédents, pour comprendre la question :\n{recent}"] if recent else []),
            f"Question de l'utilisateur : {question}",
        ]
    )
    prompt = with_speakers(SEARCH_PROMPT, transcript)
    budget = await input_budget(ctx.client, prompt, request)

    async def read(lines: list[Line]) -> list[Passage]:
        found = await generate(
            ctx.client,
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"{transcript_block(transcript, lines)}\n\n{request}"},
            ],
            SEARCH_SCHEMA,
            Search,
        )
        allowed = {line.number for line in lines}
        return [item for item in found.passages if item.segment in allowed][:MAX_NOTES_PER_PART]

    parts = await read_in_parts(ctx, transcript, budget, read, extra_steps=1)
    await ctx.progress("answering", len(parts), len(parts) + 1)
    unique = {item.segment: item for part in parts for item in part}
    return [unique[number] for number in sorted(unique)]


def _excerpts(
    transcript: Transcript, passages: list[Passage], budget: int, prefix: str = ""
) -> tuple[str, set[int]]:
    """Notes on every passage found, with as many of the original lines as possible."""
    if not passages:
        return f"<notes>\n{NOTHING_FOUND}\n</notes>", set()
    if prefix:
        return _original_lines(transcript, passages, budget, prefix)
    notes = "\n".join(f"[{item.segment}] {as_data(item.text)}" for item in passages)
    allowed = {item.segment for item in passages}
    remaining = budget - estimate_tokens(notes)
    for distance in (3, 2, 1, 0):
        numbers = {
            line.number for item in passages for line in transcript.near(item.segment, distance)
        }
        original = render([line for line in transcript.lines if line.number in numbers])
        if estimate_tokens(original) <= remaining:
            return (
                f"<transcription>\nTitre de la vidéo : {as_data(transcript.title)}\n"
                f"Extraits relevés dans toute la transcription :\n{original}\n</transcription>\n"
                f"<notes>\n{notes}\n</notes>",
                allowed | numbers,
            )
    return f"<notes>\n{notes}\n</notes>", allowed


def _original_lines(
    transcript: Transcript, passages: list[Passage], budget: int, prefix: str
) -> tuple[str, set[int]]:
    """Only the lines themselves: the notes of such a model may hold its own sources."""
    chosen: dict[int, Line] = {}
    for distance in range(4):
        for item in passages:
            for line in transcript.near(item.segment, distance):
                cost = estimate_tokens(line.render(prefix)) + 1
                if line.number not in chosen and cost <= budget:
                    chosen[line.number] = line
                    budget -= cost
    lines = [chosen[number] for number in sorted(chosen)]
    return transcript_block(transcript, lines, prefix), set(chosen)


async def answer_question(
    ctx: JobContext,
    transcript: Transcript,
    question: str,
    turns: list[Turn],
    live: LiveMessage,
) -> None:
    client = ctx.client
    mixed = client.connection.own_sources
    prompt, prefix, check = (
        (OWN_SOURCES_PROMPT, OWN_SOURCES_PREFIX, check_mixed_answer)
        if mixed
        else (PROMPT, "", check_answer)
    )
    if client.connection.knowledge_id:
        prompt = FOLDER_PROMPT
    prompt = with_speakers(prompt, transcript)
    context = await client.context_tokens()
    answer_tokens = min(MAX_ANSWER_TOKENS, context // 4)
    available = (
        context
        - answer_tokens
        - MESSAGE_OVERHEAD_TOKENS
        - estimate_tokens(prompt)
        - estimate_tokens(question)
    )
    history_reserve = context // 8
    whole = transcript_block(transcript, transcript.lines, prefix)
    whole_cost = estimate_tokens(whole)

    async def answer(data: str, allowed: set[int], history: list[Message], skipped: int) -> None:
        allowed = allowed | cited_numbers(history)
        messages: list[Message] = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": data},
            {"role": "assistant", "content": "J'ai lu ce contenu. Quelle est votre question ?"},
            *history,
            {"role": "user", "content": question},
        ]

        async def on_text(raw: str) -> None:
            await live.update(check(raw, transcript, allowed, final=False))

        live.skipped_messages = skipped
        result = await client.complete(messages, max_tokens=answer_tokens, on_text=on_text)
        final = check(result.text, transcript, allowed, final=True)
        if client.sources:
            found = client.sources
            final.sources = await ctx.db(lambda db: chat_sources(db, found))
        if result.truncated:
            final.content += "\n\n(Réponse interrompue : elle atteint la longueur maximale.)"
        await live.save(final)

    if whole_cost + history_reserve <= available:
        history, skipped = fit_history(turns, available - whole_cost, prefix)
        await ctx.progress("answering")
        try:
            await answer(whole, {line.number for line in transcript.lines}, history, skipped)
            return
        except ContextExceeded:
            pass  # the estimate was too low for this language: read in parts instead

    history, skipped = fit_history(turns, history_reserve, prefix)
    passages = await _search(ctx, transcript, question, history)
    spent = sum(estimate_tokens(message["content"]) for message in history)
    data, allowed = _excerpts(transcript, passages, available - spent, prefix)
    await answer(data, allowed, history, skipped)


class LiveMessage:
    """Answer being written: shown at once, saved every second and when it ends."""

    def __init__(self, ctx: JobContext, message_id: str) -> None:
        self.ctx = ctx
        self.message_id = message_id
        self.skipped_messages = 0
        self.answer = Answer()
        self._published = 0.0
        self._saved = time.monotonic()

    async def update(self, answer: Answer) -> None:
        self.answer = answer
        now = time.monotonic()
        if now - self._saved >= SAVE_SECONDS:
            self._saved = self._published = now
            await self.save(answer)
        elif now - self._published >= PUBLISH_SECONDS:
            self._published = now
            self.ctx.runner.publish_message(self, None)

    async def save(self, answer: Answer) -> None:
        self.answer = answer
        await self.ctx.db(lambda db: self.ctx.runner.publish_message(self, db))
