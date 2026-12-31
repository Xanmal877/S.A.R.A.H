"""Where a goal of her own comes from (#126): a trusted event first, else her drives."""

from datetime import datetime
import logging
import re

from modules import operator_stop
from modules.inner_world import store as home_store
from modules.inner_world.config import inner_world_enabled
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inbox.store import OPERATOR
from modules.memory import conversation, local_mark
from modules.soul.goals import events, own_goals, worth
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import UNATTENDED, get_goal_store
from modules.soul.experience import lessons, sureness
from modules.soul.mental_state.mental_state import EVENT_STEPS, drive_event

logger = logging.getLogger("GoalRoots")

# A kind whose end means a resource is back, and the words a goal waiting for it is blocked with.
RESOURCES = {"disk-low": r"disk|space", "model-paused": r"model", "service-failed": ""}


COMPANY_SECONDS = 3600


def tend(character_id: str, mental_state, *, observe=None, now: datetime = None,
         local_model: bool = True):
    """One look per round: end what is over, then start at most one goal; returns its id."""
    now = now or datetime.now()
    own_goals.expire(character_id, now)
    _take_due(character_id, mental_state)
    _company(character_id, mental_state)
    if operator_stop.is_stopped():
        return None
    waiting = _events(character_id, observe(character_id), mental_state) if observe else []
    if not local_model:  # she could never work on it, and it would hold her one place
        waiting = [row for row in waiting if not row[2].get(local_mark.FIELD)]
    for kind, subject, extra in _by_worth(character_id, waiting, now, mental_state.drives):
        started = _start_event(character_id, kind, subject, extra, now)
        if started:
            return started
    lived = _home_of(character_id)
    if lived:
        _finish_home(character_id, lived[1])
    started = lived and _start_home(character_id, *lived, mental_state, now)
    return started or own_goals.consider(character_id, mental_state.drives, now, mental_state)


def _take_due(character_id: str, mental_state) -> None:
    try:
        due = lessons.take_due(character_id)
    except (OSError, ValueError) as e:
        logger.warning("Could not take what waited for her mood: %s", e)
        return
    for event in due:
        if event in EVENT_STEPS:
            drive_event(mental_state, event)


def _company(character_id: str, mental_state) -> None:
    """That he talked with her, at most once for each hour of it. Only the time of a turn is read;
    a time ahead of the clock, left from before it was set back, is no time."""
    try:
        now = conversation.now()
        turns = conversation.recent_turns(character_id, OPERATOR)
        last = max((turn["at"] for turn in turns if turn["at"] <= now), default=0.0)
        with edit_state(character_id) as state:
            counted = state.get("company")
            if not (type(counted) in (int, float) and counted <= now):
                counted = 0.0
            if last < counted + COMPANY_SECONDS:
                return
            state["company"] = last
    except (OSError, ValueError) as e:
        logger.warning("Could not see whether he talked with her: %s", type(e).__name__)
        return
    drive_event(mental_state, "company")


def _by_worth(character_id: str, waiting: list, now: datetime, drives) -> list:
    """The event questions worth asking, best first; equals keep their order."""
    if not waiting:
        return []
    goals = {g["goal_id"]: g for g in get_goal_store(character_id).list_goals()}
    items = worth.his_items(character_id)
    competence = getattr(drives, "competence", 0.0)
    unsure = lessons.confidence(character_id) < sureness.LOW
    scored = []
    for kind, subject, extra in waiting:
        cause = {"kind": kind, "subject": subject}
        numbers = worth.estimate(goals, items, own_goals.STARTING[kind], cause, now)
        again = unsure and worth.second_look(goals, kind, cause)
        scored.append((worth.lean(numbers, kind, competence, again), kind, subject, extra))
    return [(kind, subject, {**extra, "worth": numbers})
            for numbers, kind, subject, extra in sorted(scored, key=lambda row: -row[0]["value"])
            if numbers["value"] >= worth.MIN_WORTH]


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


def _events(character_id: str, seen: dict, mental_state) -> list:
    """Close the goals whose condition is gone; return the conditions that have no goal yet. Trouble
    counts when it is first seen, whether or not a question can start."""
    back, new = [], []
    with edit_state(character_id) as state:
        saved = state.get("events")
        known = {k: v for k, v in saved.items() if "|" in k} if isinstance(saved, dict) else {}
        for kind, subjects in seen.items():
            if subjects is None:
                continue
            for key in [k for k in known if k.split("|", 1)[0] == kind]:
                if key.split("|", 1)[1] not in subjects:
                    del known[key]
                    back.append(tuple(key.split("|", 1)))
            for subject in subjects:
                if f"{kind}|{subject}" not in known:
                    new.append(kind)
                known.setdefault(f"{kind}|{subject}", False)
        if known or "events" in state:
            state["events"] = known
    for kind in new:
        drive_event(mental_state, "news")
        if kind in own_goals.IN_ORDER:
            drive_event(mental_state, "trouble")
    _close_gone(character_id, seen)
    for kind, subject in back:
        _wake(character_id, kind, subject)
    return sorted((kind, subject, extra) for kind, subjects in seen.items()
                  for subject, extra in (subjects or {}).items()
                  if kind in own_goals.STARTING and not known[f"{kind}|{subject}"])


def _close_gone(character_id: str, seen: dict) -> None:
    store = get_goal_store(character_id)
    for goal in store.list_active(limit=None):
        cause = goal.get("cause") or {}
        subjects = seen.get(cause.get("kind"))
        if (goal.get("origin") == own_goals.SELF and not goal.get("paused")
                and subjects is not None and cause["subject"] not in subjects):
            store.abandon_goal(goal["goal_id"], "No longer needed: the runtime sees the condition is gone.",
                               audit_actor=own_goals.SELF)


def _waits_for(goal: dict, words: str) -> bool:
    blockers = goal.get("blockers") or [""]
    return (goal["status"] == "blocked" and not goal.get("paused") and goal.get("person_id") in UNATTENDED
            and re.search(rf"\b({words})\b", str(blockers[-1]), re.IGNORECASE) is not None)


def _wake(character_id: str, kind: str, subject: str) -> None:
    """A resource is back: the goals that waited for it go on. None is started."""
    words = RESOURCES.get(kind)
    if words is None or kind == "service-failed" and not events.running(subject):
        return
    words = words or re.escape(subject.removesuffix(".service"))
    store = get_goal_store(character_id)
    with edit_state(character_id) as state:
        for goal in store.list_active(limit=None):
            if _waits_for(goal, words):
                store.activate_goal(goal["goal_id"], audit_actor=own_goals.SELF)
                state["resting"].pop(goal["goal_id"], None)


def _start_event(character_id: str, kind: str, subject: str, extra: dict, now: datetime):
    cause = {"kind": kind, "subject": subject}
    _yield_home(character_id)

    def choose(goals):
        mine = [g for g in goals.values() if g.get("origin") == own_goals.SELF]
        today = any(g.get("cause") == cause and g["created_at"][:10] == now.date().isoformat()
                    for g in mine)
        if today or not own_goals.may_ask(goals, mine, now):
            return None
        template = own_goals.STARTING[kind]
        return {**own_goals.new_fields(template, now, cause), **extra}

    started = get_goal_store(character_id).create_chosen(choose)
    if started:
        with edit_state(character_id) as state:
            state.setdefault("events", {})[f"{kind}|{subject}"] = True
    return started
