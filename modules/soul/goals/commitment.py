"""Stay with a chosen goal across rounds (#94). select_goal stays pure; this remembers."""

from contextlib import contextmanager
import logging
import os
import time
from datetime import datetime, timedelta

from modules import operator_stop
from modules.memory import local_mark
from modules.memory.json_file_store import _read_json, edit_json, load_json, locked_json, state_dir
from modules.soul.goals import goal_selection, word
from modules.soul.goals.goals import NON_TERMINAL_STATUSES, UNATTENDED, get_goal_store

logger = logging.getLogger("Commitment")

MAX_ROUNDS_IN_A_ROW = 6
REST = timedelta(hours=6)
DUE_SOON = timedelta(hours=24)


def _default() -> dict:
    return {"version": 1, "current": "", "rounds": 0, "resting": {}, "focus": ""}


def _path(character_id: str) -> str:
    return os.path.join(state_dir(character_id), "commitment.json")


def read_state(character_id: str) -> dict:
    return load_json(_path(character_id), _default())


def _set_aside_unreadable(path: str) -> None:
    """This is her own bookkeeping: a damaged file must not stop all goal work for good."""
    with locked_json(path):
        try:
            _read_json(path, _default())
        except (ValueError, RecursionError):
            aside = f"{path}.unreadable-{time.strftime('%Y%m%dT%H%M%S')}"
            os.replace(path, aside)
            logger.warning("The commitment file was unreadable; kept it as %s and started afresh", aside)


@contextmanager
def edit_state(character_id: str):
    path = _path(character_id)
    _set_aside_unreadable(path)
    with edit_json(path, _default(), only_if_changed=True) as state:
        yield state


def _deadline(goal: dict):
    try:
        due = datetime.fromisoformat(goal["deadline"])
    except (KeyError, TypeError, ValueError):
        return None
    return due.astimezone().replace(tzinfo=None) if due.tzinfo else due


def due_soon(goal: dict, now: datetime) -> bool:
    due = _deadline(goal)
    return due is not None and due - now <= DUE_SOON


def is_overdue(goal: dict, now: datetime = None) -> bool:
    due = _deadline(goal)
    return due is not None and due < (now or datetime.now())


def _key(goal: dict, now: datetime, held_back: bool) -> tuple:
    """Smaller goes first; her own goals come after anything a user asked for."""
    return (goal.get("origin") == "self",
            goal_selection.STATUS_RANK.get(goal.get("status"), 99),
            -goal.get("priority", 3), held_back, not due_soon(goal, now))


def _pick(state: dict, order: list, keys: dict, now: datetime) -> tuple:
    """The candidate for this round and why; `order` is best first."""
    awake = [c for c in order if c["goal_id"] not in state["resting"]] or order
    best = awake[0]
    current = next((c for c in awake if c["goal_id"] == state["current"]), None)
    if current is None:
        return best, "taking this up"
    if keys[best["goal_id"]] < keys[current["goal_id"]]:
        return best, "switching: this one has a better status, priority or deadline"
    if state["rounds"] < MAX_ROUNDS_IN_A_ROW or len(awake) == 1:
        return current, "staying with the goal I was on"
    state["resting"][current["goal_id"]] = (now + REST).isoformat()
    other = next(c for c in awake if c is not current)
    return other, f"resting the last one after {MAX_ROUNDS_IN_A_ROW} rounds in a row"


def _commit(state: dict, decision: dict, goals: dict, now: datetime) -> dict:
    state["resting"] = {k: v for k, v in state["resting"].items() if v > now.isoformat()}
    if state["focus"] not in goals:
        state["focus"] = ""  # the focused goal ended
    candidates = [c for c in decision["candidates"] if c["goal_id"] in goals]
    if not candidates:
        return decision
    keys = {c["goal_id"]: _key(goals[c["goal_id"]], now, c["held_back"]) for c in candidates}
    order = sorted(candidates, key=lambda c: keys[c["goal_id"]])
    focused = next((c for c in candidates if c["goal_id"] == state["focus"]), None)
    chosen, why = ((focused, "the operator asked me to focus on this") if focused
                   else _pick(state, order, keys, now))
    goal_id = chosen["goal_id"]
    state["rounds"] = state["rounds"] + 1 if goal_id == state["current"] else 1
    state["current"] = goal_id
    if is_overdue(goals[goal_id], now):
        why += "; its deadline is overdue"
    elif due_soon(goals[goal_id], now):
        why += "; its deadline is within 24 hours"
    return {**decision, "selected": chosen,
            "reason": f"{why}; {goal_selection._explain(chosen)}"}


def choose_goal(character_id: str, *, drives=None, now: datetime = None, mind=None) -> dict:
    """select_goal, held to what she is already doing."""
    if not operator_stop.is_stopped():
        whole = mind if hasattr(mind, "enneagram") else word.mind_of(character_id, drives)
        word.settle(character_id, whole, focus=read_state(character_id)["focus"], now=now)
    decision = goal_selection.select_goal(character_id, drives=drives, person_id=UNATTENDED)
    if not decision or operator_stop.is_stopped():
        return decision
    now = now or datetime.now()
    live = get_goal_store(character_id).list_active(person_id=UNATTENDED, limit=None)
    goals = {g["goal_id"]: g for g in live if g["status"] in NON_TERMINAL_STATUSES}
    with edit_state(character_id) as state:
        decision = _commit(state, decision, goals, now)
        focus = state["focus"]
    return {**decision, "focus": focus, "started": now.isoformat(timespec="microseconds")}


def forced_goal(character_id: str, *, goal_id: str, drives=None) -> dict:
    """The decision for a round the operator asked for on one goal; nothing when it cannot be worked."""
    decision = goal_selection.select_goal(character_id, drives=drives, person_id=UNATTENDED) or {}
    chosen = next((c for c in decision.get("candidates", []) if c["goal_id"] == goal_id), None)
    if chosen is None or operator_stop.is_stopped():
        return {**decision, "selected": None}
    return {**decision, "selected": chosen, "reason": "a routine of the operator's",
            "focus": read_state(character_id)["focus"],
            "started": datetime.now().isoformat(timespec="microseconds")}


def _goal_of(character_id: str, decision: dict) -> dict:
    selected = (decision or {}).get("selected")
    return (get_goal_store(character_id).get_goal(selected["goal_id"]) or {}) if selected else {}


def shown_decision(character_id: str, decision: dict, local_model: bool) -> dict:
    """The decision as this model may read it: a marked goal is its id and "kept local"."""
    if local_model or not _goal_of(character_id, decision).get(local_mark.FIELD):
        return decision
    selected = {**decision["selected"], "title": "kept local", "rationale": "", "next_action": ""}
    return {**decision, "selected": selected, "reason": "its words are kept on this computer"}


def carried(character_id: str, decision: dict, context: str, local_model: bool) -> str:
    """A local model that is given a marked goal's words is marked."""
    if local_model and _goal_of(character_id, decision).get(local_mark.FIELD):
        return local_mark.LocalContext(context)
    return context
