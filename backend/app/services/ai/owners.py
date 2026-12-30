"""Owner proposed for an action: the named person heard committing to it.

Decided by rules on the words, not by the model: the same text always gives the same answer,
it can be tested, and correcting a name changes the proposals without a new generation. A wrong
owner is worse than a missing one: any doubt gives none.
"""

from __future__ import annotations

import re

from .transcript import Line, Transcript, contains_words, normalise

# How many neighbouring passages a sentence may come from: subtitles cut sentences.
SENTENCE_REACH = 2
_END_RE = re.compile(r"[.!?…]+")
_QUOTES_RE = re.compile(r"[«»“”\"]")

_PRONOUNS = set("me m te t le la l les lui leur vous nous y en".split())
_NEGATIONS = set("pas plus jamais rien aucun aucune guere".split())
# Said of someone else's words, or of a case which may not happen.
_REPORTED = set(
    "dit dis dites disait disais disent dire disant repond repondu repondait demande demandait "
    "ecrit ecrivait raconte racontait explique expliquait promis jure pense croit style genre "
    "comme exemple imagine imaginons imaginez suppose supposons admettons".split()
)
_UNSURE = set(
    "si sinon sauf quand lorsque pourrais devrais aurais serais ferais voudrais aimerais".split()
)
# « Je » + one of these + a verb: the verb is what will be done.
_AUXILIARIES = {"vais", "dois", "compte"}
# « Je m'en occupe », « je vais le faire »… once accents and apostrophes are gone.
_ACCEPT_RE = re.compile(
    r"\bje (?:vais )?(?:donc |bien )?(?:"
    r"m en (?:occupe|occuperai|occuper|charge|chargerai|charger)"
    r"|m y (?:colle|collerai|coller|mets|mettre)"
    r"|(?:le|la|les) (?:fais|ferai|faire|gere|gererai|gerer)"
    r"|prends (?:ca|le point|le sujet|l action|la tache)"
    r")\b(?! \w+(?:er|ir|re)\b)"
)
_TAKE_CARE_RE = re.compile(
    r"\bje (?:vais )?m (?:occupe|occuperai|occuper|charge|chargerai|charger) (?:de|du|des|d)\b(.*)"
)
_INFINITIVES = {
    "enverrai": "envoyer", "renverrai": "renvoyer", "fais": "faire", "ferai": "faire",
    "lis": "lire", "mets": "mettre", "vois": "voir", "verrai": "voir", "irai": "aller",
    "paie": "payer", "paierai": "payer", "tiens": "tenir", "tiendrai": "tenir",
}  # fmt: skip
_EMPTY_WORDS = _PRONOUNS | set(
    "je j moi c est ca cela oui ok bon alors donc et du de des d au aux a un une ce cette ces mon "
    "ma mes pour qui que qu tout bien accord voila parfait merci tres vite demain aujourd hui soir "
    "matin euh ah oh sur dans avec par on tu il elle pas probleme souci note entendu compris "
    "volontiers ouais super lundi mardi mercredi jeudi vendredi samedi dimanche semaine "
    "prochaine apres midi".split()
)


def _same_verb(said: str, action: str) -> bool:
    said = _INFINITIVES.get(said, said)
    if said == action:
        return True
    needed = max(4, min(len(said), len(action)) - 2)
    return said[:needed] == action[:needed]


def _content(text: str) -> set[str]:
    """Distinctive words, without the mark of the plural."""
    return {word.rstrip("sx") for word in text.split() if word not in _EMPTY_WORDS}


def commits(
    sentence: str, action: str, *, start: int = 0, names: frozenset[str] = frozenset()
) -> bool:
    """Whether the speaker of this sentence commits, for sure, to this very action.

    `start`: position in the sentence from which the commitment must begin.
    `names`: words of the names of the speakers: « Karim, je m'en occupe » is only an address.
    """
    if _QUOTES_RE.search(sentence) or sentence.rstrip().endswith("?"):
        return False
    text, wanted = normalise(sentence), normalise(action)
    words = text.split()
    skipped = len(normalise(sentence[:start]).split())
    if _UNSURE & set(words) or " s il" in f" {text}" or "peut etre" in text:
        return False
    verbs = [word for word in wanted.split() if word.endswith(("er", "ir", "re"))]

    for position, word in enumerate(words):
        if word not in {"je", "j"} or position < skipped:
            continue
        if _REPORTED & set(words[:position]):
            return False
        rest = words[position + 1 :]
        if rest[:1] == ["n"] or rest[:1] == ["ne"]:
            continue
        tail = " ".join(words[position:])
        accepted = _ACCEPT_RE.match(tail)
        if accepted:
            # « La salle, je m'en occupe » says nothing about the other tasks.
            subject = _content(" ".join(w for w in words[:position] if w not in names))
            after = tail[accepted.end() :].split()[:2]
            if not _NEGATIONS & set(after) and (not subject or subject & _content(wanted)):
                return True
            continue
        care = _TAKE_CARE_RE.match(tail)
        if care:
            if not _NEGATIONS & set(care[1].split()[:2]) and _content(care[1]) & _content(wanted):
                return True
            continue
        while rest and rest[0] in _PRONOUNS:
            rest = rest[1:]
        if not rest or _NEGATIONS & set(rest[1:3]):
            continue
        if rest[0] in _AUXILIARIES:
            rest = rest[1:]
            while rest and rest[0] in _PRONOUNS | {"de", "d", "donc", "aller"}:
                rest = rest[1:]
        if rest and any(_same_verb(rest[0], verb) for verb in verbs):
            # The same verb about something else is another task, or an opinion: « je trouve que ».
            said = _content(" ".join(rest[1:])) or _content(
                " ".join(w for w in words[:position] if w not in names)
            )
            if rest[1:2] != ["que"] and (not said or said & _content(wanted)):
                return True
    return False


def _spoken(name: str) -> str:
    """A typed name and the same one heard: « Steph » is often transcribed « stef »."""
    return normalise(name).replace("ph", "f")


def named_passage(transcript: Transcript, number: int, name: str, action: str) -> Line | None:
    """The line closest to `number` where this name is said along with the action.

    With names before the lines, the model often cites the line of the person instead of the one
    which gives the task to them, sometimes minutes away.
    """
    wanted = _content(normalise(action)) - {"s", "l", "occuper", "faire", "assurer"}
    name = _spoken(name)
    if not wanted or not name:
        return None

    def matches(line: Line) -> bool:
        if not contains_words(_spoken(line.text), name):
            return False
        around = normalise(" ".join(item.text for item in transcript.near(line.number, 1)))
        return 2 * len(wanted & _content(around)) >= len(wanted)

    found = [line for line in transcript.lines if matches(line)]
    return min(found, key=lambda line: abs(line.number - number), default=None)


def proposed_owner(transcript: Transcript, segment: int, action: str) -> str | None:
    """The only person speaking in the cited passage, when named and committing to the action."""
    line = transcript.get(segment + 1)
    if line is None or len(line.turns) != 1 or not line.turns[0][0]:
        return None
    speaker, text = line.turns[0]
    turns = [(item.number, name, said) for item in transcript.lines for name, said in item.turns]
    here = next(i for i, turn in enumerate(turns) if turn[0] == line.number)

    def neighbours(step: int) -> list[str]:
        found = []
        for distance in range(1, SENTENCE_REACH + 1):
            index = here + step * distance
            if not 0 <= index < len(turns) or turns[index][1] != speaker:
                break
            found.append(turns[index][2])
        return found

    # The end of the sentence started before, and the beginning of the one continued after.
    before, whole = "", False
    for said in neighbours(-1):
        ends = list(_END_RE.finditer(said))
        before = f"{said[ends[-1].end() :] if ends else said} {before}"
        if ends:
            whole = True
            break
    else:
        whole = len(neighbours(-1)) < SENTENCE_REACH
    after = ""
    if not _END_RE.search(text.rstrip()[-1:]):
        for said in neighbours(1):
            end = _END_RE.search(said)
            after += " " + (said[: end.end()] if end else said)
            if end:
                break

    names = frozenset(word for _number, name, _said in turns for word in normalise(name).split())
    passage = f"{before}{text}{after}"
    position = 0
    for sentence in re.findall(r"[^.!?…]+[.!?…]*", passage):
        # Without punctuation, what comes before only serves to raise a doubt.
        start = 0 if whole else max(0, len(before) - position)
        if commits(sentence, action, start=start, names=names):
            return speaker
        position += len(sentence)
    return None
