"""Forgetting a fact or episode also erases verbatim copies in her other records.

The fact and episode stores erase their own rows. The reflection journal, the
recent conversation, action proposals, goal checkpoints, saved notes, the change
history and held notifications can hold the same words: a fact is
usually added through an add_semantic_fact proposal whose args carry it. Backups
are snapshots and are left alone.
"""
import re
import sqlite3

from modules.memory import episode_source, recall
from modules.memory.change_history import ChangeHistory
from modules.memory.conversation import erase_turns_where
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.persistent_memory import PersistentMemory
from modules.mind import habits
from modules.soul.goals.commitment import edit_state, read_state
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.soul.reflection_log.reflection_log import get_reflection_log_store
from modules import place
from modules.system import notifications

MIN_CHARS = 8


def quoting(texts):
    """A predicate for text that contains any of `texts` (case-insensitive), or None."""
    needles = {text.strip().casefold() for text in texts if isinstance(text, str)}
    needles = [needle for needle in needles if len(needle) >= MIN_CHARS]
    if not needles:
        return None
    return lambda text: isinstance(text, str) and any(needle in text.casefold() for needle in needles)


FORGOTTEN = "[forgotten]"
# Words the program reads; a forgotten text that happens to match one must not change it.
_KEPT_KEYS = frozenset(("goal_id", "status", "state", "origin", "template", "person_id", "source", "by",
                        "action", "field", "tool", "kind", "parent", "at", "created_at", "updated_at",
                        "created", "changed", "paused_at", "deadline", "due", "priority"))
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


def scrubbed(value, blank):
    """A copy of a record with `blank` applied to every text a person or model wrote in it."""
    if isinstance(value, str):
        return blank(value)
    if isinstance(value, list):
        return [scrubbed(item, blank) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: item if key in _KEPT_KEYS and isinstance(item, str) else scrubbed(item, blank)
            for key, item in value.items()}


def sentence_blank(texts, quoted):
    """Text -> the same text with every sentence that quotes `texts` replaced."""
    needles = [text.strip() for text in texts if isinstance(text, str) and len(text.strip()) >= MIN_CHARS]

    def blank(text):
        if not quoted(text):
            return text
        hits = [found.span() for needle in needles
                for found in re.finditer(re.escape(needle), text, re.IGNORECASE)]
        ends = [found.span() for found in _SENTENCE_END.finditer(text)]
        parts, start = [], 0
        for stop, after in [*ends, (len(text), len(text))]:
            hit = any(first < stop and last > start for first, last in hits)
            parts.append((FORGOTTEN if hit else text[start:stop]) + text[stop:after])
            start = after
        done = "".join(parts)
        return FORGOTTEN if quoted(done) or not hits else done
    return blank


def _close_hers(character_id, texts, quoted) -> None:
    """A goal of her own that quotes the words is closed and its text erased at once."""
    from modules.soul.goals import controls

    store, blank = get_goal_store(character_id), sentence_blank(texts, quoted)
    for goal_id, goal in store.to_dict()["goals"].items():
        if goal.get("origin") != "self" or scrubbed(goal, blank) == goal:
            continue
        if goal["status"] not in ("completed", "abandoned"):
            controls.apply(character_id, "drop", goal_id, "forgotten")
        store.rewrite(goal_id, lambda record: record.update(scrubbed(record, blank)))


def retelling(texts):
    """A predicate for a turn that tells one of `texts` in other words: it holds a name from it or
    at least half of its content words. For the recent conversation only, which is gone after a day
    anyway, so taking a turn too many costs little and leaving one tells her what was forgotten."""
    facts = []
    for text in filter(None, texts):
        names = {word.casefold() for word in re.findall(r"(?<=\s)[^\W\d_]{3,}", text) if word[0].isupper()}
        wanted = recall.terms(text)
        facts.append((names & set(wanted), wanted))

    def tells(turn) -> bool:
        words = set(recall._words(f"{turn['user']} {turn['reply']}"))
        for names, wanted in facts:
            found = {term for term in wanted if any(recall._same_word(term, word) for word in words)}
            if found & names or len(found) >= max(2, len(wanted) / 2):
                return True
        return False
    return tells


def _unlink_quoting(character_id, quoted, retells) -> None:
    """A memory whose original passage says the forgotten words no longer leads to it, and a kept
    passage that tells them in other words goes like the turn it copies."""
    store = get_episodic_store(character_id)

    def holds(episode) -> bool:
        text = episode_source.passage(character_id, episode)[0]
        return quoted(text) or bool(text and episode["origin_kind"] == "talk"
                                    and retells({"user": text, "reply": ""}))

    try:
        store.drop_sources([episode["id"] for episode in store.linked() if holds(episode)])
    except sqlite3.Error:
        raise ValueError("the memories' sources could not be checked") from None


def _unkeep(character_id, quoted) -> None:
    """What she kept to tell him, and what she last turned over, lose the words too."""
    def stays(row):
        return not any(quoted(text) for text in (row if isinstance(row, list) else [row]))

    names = ("to_tell", "mused_facts", "mused_whats")
    state = read_state(character_id)
    if all(map(stays, [row for name in names for row in state.get(name) or []])):
        return
    with edit_state(character_id) as state:
        for name in names:
            if name in state:
                state[name] = list(filter(stays, state[name]))


def erase_quotes(character_id, texts) -> dict:
    """Erase copies of `texts`; returns how many records each place lost or changed."""
    quoted = quoting(texts)
    if quoted is None:
        return {"journal": 0, "conversation": 0, "proposals": 0}
    retells = retelling(texts)
    erased = {
        "journal": get_reflection_log_store(character_id).erase_where(quoted),
        "conversation": erase_turns_where(
            character_id, lambda turn: quoted(turn["user"]) or quoted(turn["reply"]) or retells(turn)),
        "proposals": get_action_proposal_store(character_id).erase_quotes(quoted),
    }
    # Last: a damaged file here must not leave the copies above in place.
    notifications.erase_held(quoted)
    place.erase_quoting(quoted)
    get_identity_state(character_id).forget_quoting(quoted)
    _close_hers(character_id, texts, quoted)
    erased["goals"] = get_goal_store(character_id).erase_checkpoints(quoted)
    get_person_profile_store(character_id).erase_where(quoted)
    habits.forget_quoting(character_id, texts)
    _unkeep(character_id, quoted)
    _unlink_quoting(character_id, quoted, retells)
    PersistentMemory(character_id=character_id).erase_where(quoted)
    ChangeHistory(character_id=character_id).erase_where(quoted)
    return erased
