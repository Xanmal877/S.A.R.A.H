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
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.soul.reflection_log.reflection_log import get_reflection_log_store
from modules.system import notifications

MIN_CHARS = 8


def quoting(texts):
    """A predicate for text that contains any of `texts` (case-insensitive), or None."""
    needles = {text.strip().casefold() for text in texts if isinstance(text, str)}
    needles = [needle for needle in needles if len(needle) >= MIN_CHARS]
    if not needles:
        return None
    return lambda text: isinstance(text, str) and any(needle in text.casefold() for needle in needles)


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


def _unlink_quoting(character_id, quoted) -> None:
    """A memory whose original passage says the forgotten words no longer leads to it."""
    store = get_episodic_store(character_id)
    try:
        store.drop_sources([episode["id"] for episode in store.linked()
                            if quoted(episode_source.passage(character_id, episode)[0])])
    except sqlite3.Error:
        raise ValueError("the memories' sources could not be checked") from None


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
    get_identity_state(character_id).forget_quoting(quoted)
    get_goal_store(character_id).erase_checkpoints(quoted)
    get_person_profile_store(character_id).erase_where(quoted)
    _unlink_quoting(character_id, quoted)
    PersistentMemory(character_id=character_id).erase_where(quoted)
    ChangeHistory(character_id=character_id).erase_where(quoted)
    return erased
