"""Stay with a chosen goal across rounds (#94). select_goal stays pure; this remembers."""

from contextlib import contextmanager
import json
import logging
import os
import time
from datetime import datetime, timedelta

from modules import operator_stop
from modules.memory import local_mark
from modules.memory.json_file_store import _read_json, edit_json, load_json, locked_json, state_dir
from modules.soul.goals import goal_selection, wants, word
from modules.soul.goals.goal_selection import due_soon, is_overdue
from modules.soul.goals.goals import NON_TERMINAL_STATUSES, UNATTENDED, get_goal_store

logger = logging.getLogger("Commitment")

MAX_ROUNDS_IN_A_ROW = 6
REST = timedelta(hours=6)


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


def pot_spent(character_id: str, now: datetime = None) -> int:
    """Tools unattended rounds have run today, whoever's the round was."""
    saved = read_state(character_id).get("pot")
    day = (now or datetime.now()).date().isoformat()
    return saved["n"] if isinstance(saved, dict) and saved.get("day") == day else 0


def spend(character_id: str, requests: int, now: datetime = None) -> None:
    spent = pot_spent(character_id, now) + requests
    with edit_state(character_id) as state:
        state["pot"] = {"day": (now or datetime.now()).date().isoformat(), "n": spent}


def pot_empty(character_id: str, now: datetime = None) -> bool:
    return pot_spent(character_id, now) >= wants.RULES["pot"]


def need_mark(goal: dict, state: dict) -> str:
    """What has to change before a goal nothing of hers fits is taken up again."""
    steps = [step["text"] for step in goal.get("steps") or []]
    return json.dumps([goal.get("title"), goal.get("next_action"), goal.get("desired_outcome"),
                       goal.get("priority"), steps, state.get("focus") == goal.get("goal_id")])


def let_go(character_id: str) -> None:
    """Something else got the round: the rounds in a row are broken."""
    with edit_state(character_id) as state:
        state["current"], state["rounds"] = "", 0


def _pick(state: dict, order: list, now: datetime) -> tuple:
    """The candidate for this round and why; `order` is best first."""
    awake = [c for c in order if c["goal_id"] not in state["resting"]] or order
    best = awake[0]
    current = next((c for c in awake if c["goal_id"] == state["current"]), None)
    if current is None:
        return best, "taking this up"
    if best["pull"] > current["pull"] + wants.RULES["stay"]:
        return best, "switching: this one pulls harder"
    if state["rounds"] < MAX_ROUNDS_IN_A_ROW or len(awake) == 1:
        return current, "staying with the goal I was on"
    state["resting"][current["goal_id"]] = (now + REST).isoformat()
    other = next(c for c in awake if c is not current)
    return other, f"resting the last one after {MAX_ROUNDS_IN_A_ROW} rounds in a row"


def _commit(state: dict, decision: dict, goals: dict, now: datetime) -> dict:
    state["resting"] = {k: v for k, v in state["resting"].items() if v > now.isoformat()}
    if state["focus"] not in goals:
        state["focus"] = ""  # the focused goal ended
    needs = state.get("needs") or {}
    candidates = [c for c in decision["candidates"] if c["goal_id"] in goals
                  and needs.get(c["goal_id"]) != need_mark(goals[c["goal_id"]], state)]
    if not candidates:
        return {**decision, "selected": None}
    focused = next((c for c in candidates if c["goal_id"] == state["focus"]), None)
    chosen, why = ((candidates[0], "a responsibility he configured") if candidates[0]["must"]
                   else (focused, "the operator asked me to focus on this") if focused
                   else _pick(state, candidates, now))
    goal_id = chosen["goal_id"]
    if goal_id in state["resting"]:  # everything rests: nothing is counted, so it wakes with its rounds whole
        state["current"], state["rounds"] = "", 0
    else:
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
    now = now or datetime.now()
    whole = mind if hasattr(mind, "enneagram") else word.mind_of(character_id, drives)
    if not operator_stop.is_stopped():
        word.settle(character_id, whole, focus=read_state(character_id)["focus"], now=now)
    state = read_state(character_id)
    worked = {gid: at for gid, at in (state.get("done") or {}).items() if gid != state["focus"]}  # his order stands
    decision = goal_selection.select_goal(character_id, drives=drives, person_id=UNATTENDED, mind=whole,
                                          now=now, worked=worked)
    if not decision or operator_stop.is_stopped():
        return decision
    if pot_empty(character_id, now) and not any(c["must"] for c in decision["candidates"]):
        return {**decision, "selected": None}  # no round will run, so none is counted against a goal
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
