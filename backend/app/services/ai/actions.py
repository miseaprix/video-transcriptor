"""Actions and decisions, with an owner and a due date only when they are said."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from .owners import named_passage, proposed_owner
from .reading import DATA_RULES, input_budget, read_in_parts, transcript_block, with_speakers
from .structured import NUMBER, OPTIONAL_STRING, STRING, LineNumber, arr, generate, obj
from .transcript import Line, Transcript, contains_words, normalise

if TYPE_CHECKING:
    from ...models import AiItem
    from .jobs import JobContext

# Owner and due date are looked for this many lines around the cited one.
NEARBY_LINES = 6
SAME_TEXT_RATIO = 0.72
# Words which designate nobody once the voices are unknown.
NOBODY = set(
    "je tu il elle on nous vous ils elles moi toi lui leur eux quelqu un une quelqu'un "
    "personne tous tout le la les monde equipe".split()
)


class Action(BaseModel):
    segment: LineNumber
    text: str = Field(min_length=1, max_length=1_000)
    owner: str | None = Field(default=None, max_length=1_000)
    due: str | None = Field(default=None, max_length=1_000)


class Decision(BaseModel):
    segment: LineNumber
    text: str = Field(min_length=1, max_length=1_000)


class Extraction(BaseModel):
    actions: list[Action]
    decisions: list[Decision]


SCHEMA = obj(
    nature=STRING,  # unused here: naming it first helps the model to leave a tutorial empty
    actions=arr(obj(segment=NUMBER, text=STRING, owner=OPTIONAL_STRING, due=OPTIONAL_STRING)),
    decisions=arr(obj(segment=NUMBER, text=STRING)),
)

PROMPT = f"""\
Tu relèves les actions et les décisions dites dans une vidéo, en français.
{DATA_RULES}

Contenu attendu :
- nature : ce qu'est la vidéo en quelques mots (réunion de travail, tutoriel, cours, publicité, \
entretien…). Dans un tutoriel, un cours ou une publicité, les conseils au public et les faits \
racontés ne sont ni des actions ni des décisions : actions et decisions sont alors des listes vides.
- actions : les tâches concrètes que quelqu'un s'engage à faire ou est chargé de faire après la \
réunion. text commence par un verbe à l'infinitif et se comprend seul, sans « eux » ni « cela ». \
owner est le nom de la personne ou du service qui en est chargé, recopié du texte, sinon null. due \
est l'échéance recopiée mot pour mot du texte, sinon null.{{owner_rule}}
- decisions : tous les choix arrêtés, en une phrase complète : ce qui est validé, fixé, abandonné, \
et aussi ce qui est refusé. Une hésitation, une idée ou une proposition en attente n'est pas une \
décision : n'en parle pas, et n'écris pas qu'une décision manque.
- segment : le numéro de la ligne où l'action ou la décision est dite.{{segment_rule}}
Garde l'essentiel : d'abord les tâches confiées à quelqu'un ou datées, puis seulement les \
principales autres, dix actions au plus. Réunis en une seule action les vérifications de détail \
d'un même travail. Écarte les remarques générales et les bonnes intentions. Ne répète pas la même \
chose sous deux formes. Des listes vides sont une bonne réponse si rien n'est demandé ni décidé."""


# Only with named voices: without them, the prompt does not change.
_OWNER_RULE = """ Le nom placé devant une ligne dit qui parle, pas qui est \
chargé de la tâche : ne le recopie jamais dans owner. Pour « je m'en occupe », owner est null."""
_SEGMENT_RULE = """ Si quelqu'un s'engage à faire la tâche, c'est la ligne où \
il s'engage."""


def _prompt(transcript: Transcript) -> str:
    named = bool(transcript.voices)
    return (
        with_speakers(PROMPT, transcript)
        .replace("{owner_rule}", _OWNER_RULE if named else "")
        .replace("{segment_rule}", _SEGMENT_RULE if named else "")
    )


@dataclass(frozen=True)
class Item:
    kind: Literal["action", "decision"]
    text: str
    segment: int
    start: float
    owner: str | None = None
    due: str | None = None
    # Named voice given by the model and said with the action, for the user to confirm.
    named: str | None = None

    def columns(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "owner": self.owner,
            "due": self.due,
            "segment": self.segment,
            "start_seconds": self.start,
        }


def said(value: str | None, lines: list[Line]) -> str | None:
    """The value when its words are really spoken in these lines, otherwise None."""
    cleaned = " ".join((value or "").split()).strip(" .")
    words = normalise(cleaned)
    if not words or len(cleaned) > 200 or words in {"null", "none"}:
        return None
    if contains_words(normalise(" ".join(line.text for line in lines)), words):
        return cleaned
    return None


def same_text(left: str, right: str) -> bool:
    a, b = normalise(left), normalise(right)
    return a == b or SequenceMatcher(None, a, b).ratio() >= SAME_TEXT_RATIO


def _clean(found: Extraction, transcript: Transcript, allowed: set[int]) -> list[Item]:
    items: list[Item] = []
    for action in found.actions:
        line = transcript.get(action.segment)
        if line is None or action.segment not in allowed:
            continue
        nearby = transcript.near(action.segment, NEARBY_LINES)
        owner = said(action.owner, nearby)
        if owner and set(normalise(owner).split()) <= NOBODY:
            owner = None
        # The label of the line, perhaps not a name which was said: the voices have their own rule.
        if owner and normalise(owner) in {normalise(name) for name, _text in line.turns}:
            owner = None
        due = said(action.due, nearby)
        named = None
        if owner is None and not proposed_owner(transcript, line.segment, action.text):
            named = transcript.speaker(action.owner)
            passage = named and named_passage(transcript, line.number, named, action.text)
            if passage and passage.number in allowed:
                line = passage
            else:
                named = None
        items.append(
            Item(
                "action",
                action.text.strip(),
                line.segment,
                line.start,
                owner=owner,
                due=due,
                named=named,
            )
        )
    for decision in found.decisions:
        line = transcript.get(decision.segment)
        if line is not None and decision.segment in allowed:
            items.append(Item("decision", decision.text.strip(), line.segment, line.start))
    return items


async def extract_actions(ctx: JobContext, transcript: Transcript) -> tuple[list[Item], int]:
    prompt = _prompt(transcript)
    budget = await input_budget(ctx.client, prompt)

    async def read(lines: list[Line]) -> list[Item]:
        found = await generate(
            ctx.client,
            [
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": transcript_block(transcript, lines)
                    + "\n\nRelève les actions et les décisions de ce contenu.",
                },
            ],
            SCHEMA,
            Extraction,
        )
        return _clean(found, transcript, {line.number for line in lines})

    parts = await read_in_parts(ctx, transcript, budget, read)
    unique: list[Item] = []
    for item in sorted((item for part in parts for item in part), key=lambda item: item.segment):
        if not any(item.kind == other.kind and same_text(item.text, other.text) for other in unique):
            unique.append(item)
    return unique, len(parts)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)  # SQLite drops it


def merge_items(
    current: Sequence[AiItem], generated: list[Item], *, replace_before: datetime | None
) -> tuple[list[AiItem], list[Item]]:
    """Rows to delete and items to add after a new generation.

    What the user changed is kept, and not duplicated by a similar generated item. With
    `replace_before`, the user agreed to lose the changes made until then: those made while
    the model was working are still kept.
    """

    def is_kept(item: AiItem) -> bool:
        if item.modified_at is None:
            return False
        return replace_before is None or _aware(item.modified_at) > _aware(replace_before)

    kept = [item for item in current if is_kept(item)]
    added = [
        item
        for item in generated
        if not any(
            item.kind == other.kind
            and (
                same_text(item.text, other.text)
                # A reworded correction still points to the same line.
                or (item.segment == other.segment and item.kind == "action")
            )
            for other in kept
        )
    ]
    return [item for item in current if not is_kept(item)], added
