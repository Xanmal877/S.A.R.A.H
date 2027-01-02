"""What she turns over: one concrete subject, her take on it, what comes of it. All by rule."""
from datetime import datetime
from collections import Counter
import hashlib
import json
import logging
from typing import NamedTuple

from modules.memory import local_mark
from modules.mind import consequence, notes, subjects, taste
from modules.mind.subjects import RULES, Subject
from modules.soul.goals.commitment import edit_state, read_state

logger = logging.getLogger("Musing")


class Musing(NamedTuple):
    subject: str
    line: str
    turned: dict  # subject, source, take, consequence: what the journal records


def _mark(subject: Subject) -> str:
    return hashlib.sha256(json.dumps(subject[:3], sort_keys=True).encode()).hexdigest()[:16]


def take(subject: Subject, mind) -> str:
    """For, against or flat: her taste, how it came out and her mood."""
    about = f"{subject.what} {subject.slots['found']}" if subject.source == "book" else subject.what
    like = taste.lean(about, mind)
    if subject.went is not None:
        like += RULES["succeeded" if subject.went else "failed"]
    if getattr(getattr(mind, "drives", None), "stress", 0.0) >= notes.WORDS["cross_at"]:
        like += RULES["cross"]
    return "for" if like > RULES["like_at"] else "against" if like < -RULES["like_at"] else "flat"


def _places(rows: list) -> Counter:
    return Counter(place for row in rows for place in row)


def choose(found: list, state: dict) -> tuple:
    """(subject, how long the chain now is) or (None, 0). What the last thought started may go on,
    three at most; else the thing and the source she has left alone longest. No home object gets more
    than `place_most` of any `place_window` thoughts."""
    mused, places = state.get("mused") or [], state.get("mused_places") or []
    facts = [fact for fact in (state.get("mused_facts") or []) if fact]
    often = _places(places[-RULES["place_window"]:])
    fresh = [s for s in found if _mark(s) not in mused and s.slots.get("found") not in facts
             and all(often[place] < RULES["place_most"] for place in s.places)]
    chain, used = state.get("chain") or {}, state.get("mused_sources") or []
    length = chain.get("n", RULES["chain_most"])
    on = [s for s in fresh if s.what == chain.get("what") and s.source != chain.get("source")]
    if on and length < RULES["chain_most"]:
        return on[0], length + 1
    lately, near = (state.get("mused_whats") or [])[-RULES["apart"]:], _places(places[-RULES["place_apart"]:])
    rested = [s for s in fresh if not any(near[place] for place in s.places)] or fresh
    other = ([s for s in rested if s.what not in lately]
             or [s for s in rested if s.what != chain.get("what")] or rested)
    if not other:
        return None, 0
    last = {source: number for number, source in enumerate(used)}
    return min(other, key=lambda s: (sum(often[place] for place in s.places), last.get(s.source, -1))), 1


def _group(subject: Subject) -> str:
    return "want_new" if subject.source == "want" and not subject.slots["found"] else subject.source


def _say(character: str, subject: Subject, how: str, mind) -> str:
    line = notes.line(character, f"{_group(subject)}_{how}", mind, _mark(subject), what=subject.what, **subject.slots)
    known = subject.slots.get("known", "")
    return f"{line} {known}" if known and len(line) + len(known) < notes.WORDS["limit"] else line


def _and_then(character: str, subject: Subject, line: str, came: str, mind, repeats) -> str:
    if came == "nothing":
        return line
    tail = notes.line(character, f"then_{came}", mind, _mark(subject), what=subject.what,
                      topic=consequence.wonders(subject))
    whole = f"{line} {tail}"
    return whole if len(whole) <= notes.WORDS["limit"] and not repeats(whole) else line


def _new(character: str, found: list, state: dict, mind, repeats) -> tuple:
    """(subject, chain, take, sentence) of the first that does not say again what she just thought.
    It is settled before anything comes of it, so that nothing comes of a thought she does not write down."""
    left = list(found)
    while True:
        subject, length = choose(left, state)
        if subject is None:
            return None, 0, "", ""
        how = take(subject, mind)
        line = _say(character, subject, how, mind)
        if not repeats(line):
            return subject, length, how, line
        left.remove(subject)


def muse(character: str, mind, local: bool, now: datetime = None, repeats=lambda _text: False):
    """One thing turned over, or None when her records hold nothing new."""
    found = subjects.all_of(character, mind, local, now or datetime.now(), logger)
    state = read_state(character)
    subject, length, how, line = _new(character, found, state, mind, repeats)
    if subject is None:
        return None
    came = consequence.follow(character, subject, how, mind, len(state.get("mused") or []))
    with edit_state(character) as state:
        state["mused"] = [*(state.get("mused") or []), _mark(subject)][-RULES["kept"]:]
        state["mused_sources"] = [*(state.get("mused_sources") or []), subject.source][-RULES["kept"]:]
        state["mused_facts"] = [*(state.get("mused_facts") or []), subject.slots.get("found", "")][-RULES["apart"]:]
        state["mused_whats"] = [*(state.get("mused_whats") or []), subject.what][-RULES["apart"]:]
        state["mused_places"] = [*(state.get("mused_places") or []), list(subject.places)][-RULES["kept"]:]
        state["chain"] = {"what": subject.what, "source": subject.source,
                          "n": length if came != "nothing" else RULES["chain_most"]}
    line = _and_then(character, subject, line, came, mind, repeats)
    turned = {"subject": subject.what, "source": subject.source, "take": how, "consequence": came}
    if local_mark.on():
        turned[local_mark.FIELD] = True
    return Musing(subject.what, line, turned)


def told(character: str, what: str) -> None:
    """She said it: it is not kept for him any longer."""
    with edit_state(character) as state:
        state["to_tell"] = [row for row in state.get("to_tell") or [] if row[0] != what]


def to_tell(character: str, local: bool = True) -> list:
    """What she keeps to tell him, newest first: (about what, the fact)."""
    rows = read_state(character).get("to_tell") or []
    return [(row[0], row[1]) for row in rows[::-1] if local or not row[2]]
