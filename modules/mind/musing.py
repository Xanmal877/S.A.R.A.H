"""What she turns over: one concrete subject, her take on it, what comes of it. All by rule."""
from datetime import datetime
import hashlib
import json
import logging
from typing import NamedTuple

from modules.memory import local_mark
from modules.mind import associations, consequence, notes, subjects, taste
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


def choose(found: list, state: dict) -> tuple:
    """(subject, how long the chain now is) or (None, 0). What the last thought started may go on,
    three at most; else the source she has left alone longest."""
    mused = state.get("mused") or []
    facts = [fact for fact in (state.get("mused_facts") or []) if fact]
    fresh = [s for s in found if _mark(s) not in mused and s.slots.get("found") not in facts]
    chain, used = state.get("chain") or {}, state.get("mused_sources") or []
    length = chain.get("n", RULES["chain_most"])
    on = [s for s in fresh if s.what == chain.get("what") and s.source != chain.get("source")]
    if on and length < RULES["chain_most"]:
        return on[0], length + 1
    lately = (state.get("mused_whats") or [])[-RULES["apart"]:]
    other = ([s for s in fresh if s.what not in lately]
             or [s for s in fresh if s.what != chain.get("what")] or fresh)
    if not other:
        return None, 0
    last = {source: number for number, source in enumerate(used)}
    return min(other, key=lambda s: last.get(s.source, -1)), 1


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
        if subject.source == 'lookup':
            how, line = 'flat', 'One page is an unverified report. I need independent evidence.'
        else:
            how = take(subject, mind)
            line = _say(character, subject, how, mind)
        if not repeats(line):
            return subject, length, how, line
        left.remove(subject)


def _review(character, state, repeats, local):
    """Save the evidence handles, not a durable paraphrase of something he can erase."""
    try:
        with local_mark.scope(local and not local_mark.cloud()):
            findings = associations.find(character, '', idle=True)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        logger.warning('Could not review evidence: %s', type(exc).__name__)
        return None
    for result in findings:
        refs = list(result.refs)
        mark = _mark(Subject('reasoning', result.rule, {'refs': refs, 'confidence': result.confidence}))
        if mark in (state.get('mused') or []):
            continue
        unsettled = result.rule == 'conflict'
        line = ('The accounts disagree. I need more evidence.' if unsettled else
                f'I found a possible link ({result.rule}). It is an inference, not an observation.')
        if repeats(line):
            continue
        result.mark()
        with edit_state(character) as current:
            current['mused'] = [*(current.get('mused') or []), mark][-RULES['kept']:]
            current['mused_sources'] = [*(current.get('mused_sources') or []), 'reasoning'][-RULES['kept']:]
        turned = {'subject': result.rule, 'source': 'reasoning', 'take': 'open' if unsettled else 'tentative',
                  'consequence': 'nothing', 'evidence': refs, 'confidence': result.confidence}
        if local_mark.on() or any(e.local for e in result.evidence):
            turned[local_mark.FIELD] = True
        return Musing(result.rule, line, turned)
    return None


def muse(character: str, mind, local: bool, now: datetime = None, repeats=lambda _text: False):
    """One thing turned over, or None when her records hold nothing new."""
    state = read_state(character)
    review_last = (state.get('mused_sources') or [None])[-1] == 'reasoning'
    if not review_last and (review := _review(character, state, repeats, local)):
        return review
    found = subjects.all_of(character, mind, local, now or datetime.now(), logger)
    subject, length, how, line = _new(character, found, state, mind, repeats)
    if subject is None:
        return _review(character, state, repeats, local) if review_last else None
    came = consequence.follow(character, subject, how, mind, len(state.get("mused") or []))
    with edit_state(character) as state:
        state["mused"] = [*(state.get("mused") or []), _mark(subject)][-RULES["kept"]:]
        state["mused_sources"] = [*(state.get("mused_sources") or []), subject.source][-RULES["kept"]:]
        state["mused_facts"] = [*(state.get("mused_facts") or []), subject.slots.get("found", "")][-RULES["apart"]:]
        state["mused_whats"] = [*(state.get("mused_whats") or []), subject.what][-RULES["apart"]:]
        state["chain"] = {"what": subject.what, "source": subject.source,
                          "n": length if came != "nothing" else RULES["chain_most"]}
    line = _and_then(character, subject, line, came, mind, repeats)
    turned = {"subject": subject.what, "source": subject.source, "take": how, "consequence": came}
    if subject.source == 'lookup':
        turned['evidence'] = [subject.slots['ref']]
        if subject.slots['local']:
            local_mark.turn_on()
            turned[local_mark.FIELD] = True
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
