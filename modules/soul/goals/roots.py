"""Where a goal of her own comes from (#126): a trusted event first, else her drives."""

from datetime import datetime
import logging

from modules import operator_stop
from modules.soul.goals import own_goals
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import get_goal_store

logger = logging.getLogger("GoalRoots")


def tend(character_id: str, mental_state, *, observe=None, now: datetime = None):
    """One look per round: end what is over, then start at most one goal; returns its id."""
    now = now or datetime.now()
    own_goals.expire(character_id, now)
    if operator_stop.is_stopped():
        return None
    waiting = _events(character_id, observe(character_id), now) if observe else []
    for kind, subject, extra in waiting:
        started = _start_event(character_id, kind, subject, extra, now)
        if started:
            return started
    return own_goals.consider(character_id, mental_state.drives, now)


def _events(character_id: str, seen: dict, now: datetime) -> list:
    """Close the goals whose condition is gone; return the conditions that have no goal yet."""
    with edit_state(character_id) as state:
        known = dict(state.get("events") or {})
        for kind, subjects in seen.items():
            if subjects is None:
                continue
            for key in [k for k in known if k.split("|", 1)[0] == kind]:
                if key.split("|", 1)[1] not in subjects:
                    del known[key]
            for subject in subjects:
                known.setdefault(f"{kind}|{subject}", False)
        if known or "events" in state:
            state["events"] = known
    _close_gone(character_id, seen)
    return sorted((kind, subject, extra) for kind, subjects in seen.items()
                  for subject, extra in (subjects or {}).items()
                  if not known[f"{kind}|{subject}"])


def _close_gone(character_id: str, seen: dict) -> None:
    store = get_goal_store(character_id)
    for goal in store.list_active(limit=None):
        cause = goal.get("cause") or {}
        subjects = seen.get(cause.get("kind"))
        if (goal.get("origin") == own_goals.SELF and not goal.get("paused")
                and subjects is not None and cause["subject"] not in subjects):
            store.abandon_goal(goal["goal_id"], "No longer needed: the runtime sees the condition is gone.",
                               audit_actor=own_goals.SELF)


def _start_event(character_id: str, kind: str, subject: str, extra: dict, now: datetime):
    cause = {"kind": kind, "subject": subject}

    def choose(goals):
        mine = [g for g in goals.values() if g.get("origin") == own_goals.SELF]
        today = any(g.get("cause") == cause and g["created_at"][:10] == now.date().isoformat()
                    for g in mine)
        if today or not own_goals.may_start(goals, mine, now):
            return None
        template = own_goals.EVENT_TEMPLATES[kind]
        return {**own_goals.new_fields(template, now, cause), **extra}

    started = get_goal_store(character_id).create_chosen(choose)
    if started:
        with edit_state(character_id) as state:
            state.setdefault("events", {})[f"{kind}|{subject}"] = True
    return started
