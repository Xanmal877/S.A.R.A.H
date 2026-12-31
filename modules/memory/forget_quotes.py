"""Forgetting a fact or episode also erases verbatim copies in her other records.

The fact and episode stores erase their own rows. The reflection journal, the
recent conversation, action proposals, goal checkpoints and held
notifications can hold the same words: a fact is
usually added through an add_semantic_fact proposal whose args carry it. Backups
are snapshots and are left alone.
"""
from modules.memory.conversation import erase_turns_where
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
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


def erase_quotes(character_id, texts) -> dict:
    """Erase copies of `texts`; returns how many records each place lost or changed."""
    quoted = quoting(texts)
    if quoted is None:
        return {"journal": 0, "conversation": 0, "proposals": 0}
    erased = {
        "journal": get_reflection_log_store(character_id).erase_where(quoted),
        "conversation": erase_turns_where(character_id, lambda turn: quoted(turn["user"]) or quoted(turn["reply"])),
        "proposals": get_action_proposal_store(character_id).erase_quotes(quoted),
    }
    # Last: a damaged file here must not leave the copies above in place.
    notifications.erase_held(quoted)
    get_identity_state(character_id).forget_quoting(quoted)
    get_goal_store(character_id).erase_checkpoints(quoted)
    return erased
