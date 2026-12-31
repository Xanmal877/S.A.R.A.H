"""Where a goal of her own comes from (#126): a trusted event first, else her drives."""

from datetime import datetime
import logging

from modules import operator_stop
from modules.inner_world import store as home_store
from modules.inner_world.config import inner_world_enabled
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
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
    lived = _home_of(character_id)
    if lived:
        _finish_home(character_id, lived[1])
    started = lived and _start_home(character_id, *lived, mental_state, now)
    return started or own_goals.consider(character_id, mental_state.drives, now)


def _home_of(character_id: str):
    """(home, state) of her simulated home; None when off, unlived or unreadable."""
    if not inner_world_enabled():
        return None
    try:
        home = load_home()
        state = home_store.read_state(character_id, home)
    except (OSError, ValueError) as e:
        logger.warning("Could not look into her home: %s", e)
        return None
    return None if state is None else (home, state)


def _finish_home(character_id: str, state: dict) -> None:
    store = get_goal_store(character_id)
    for goal in store.list_active(limit=None):
        cause = goal.get("cause") or {}
        if cause.get("kind") != "home" or goal.get("paused"):
            continue
        row = next((r for r in state["history"]
                    if r["action"] == cause["subject"] and r["at"] > cause["since"]), None)
        if row:
            store.complete_goal(goal["goal_id"], f"In her simulated home: {row['noticed']}",
                                audit_actor=own_goals.SELF)


def _calls(home: dict, state: dict, mental_state, used: set):
    """The new or changed thing there that a drive cares about most; None when nothing does."""
    if state["paused"]:
        return None
    rows = [row for row in InnerLife(home, state).rank(mental_state)
            if row["curious"] and row["blocked"] is None and row["id"] not in used
            and row["drive_value"] >= own_goals.HOME_DRIVE_MINIMUM]
    return min(rows, key=lambda r: (-r["drive_value"], -r["pull"], r["id"]), default=None)


def _start_home(character_id: str, home: dict, state: dict, mental_state, now: datetime):
    def choose(goals):
        mine = [g for g in goals.values() if g.get("origin") == own_goals.SELF]
        visits = [g for g in mine if g.get("template") == own_goals.HOME_TEMPLATE["id"]]
        today = sum(g["created_at"][:10] == now.date().isoformat() for g in visits)
        if today >= own_goals.HOME_PER_DAY or not own_goals.may_start(goals, mine, now):
            return None
        since = (now - own_goals.HOME_COOLDOWN).isoformat()
        row = _calls(home, state, mental_state,
                     {g["cause"]["subject"] for g in visits if g["created_at"] > since})
        if row is None:
            return None
        cause = {"kind": "home", "subject": row["id"], "since": state["world_seconds"],
                 "why": f"{row['curious']}; her {row['drive']} drive is {row['drive_value']:.2f}"}
        fields = own_goals.new_fields(own_goals.HOME_TEMPLATE, now, cause)
        return {**fields, "title": own_goals.HOME_TEMPLATE["title"].format(subject=row["label"])}

    return get_goal_store(character_id).create_chosen(choose)


def _yield_home(character_id: str) -> None:
    """Something real came up: the errand in her home gives up its place."""
    store = get_goal_store(character_id)
    for goal in store.list_active(limit=None):
        if goal.get("template") == own_goals.HOME_TEMPLATE["id"] and not goal.get("paused"):
            store.abandon_goal(goal["goal_id"], "Something real came up first.", audit_actor=own_goals.SELF)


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
    _yield_home(character_id)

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
