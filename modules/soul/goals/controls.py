"""The operator's controls over goals (#94): list, focus, pause, resume, drop."""

from datetime import datetime
import sys

from modules import audit_log
from modules.memory import local_mark
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import outlook, step_edits, worth
from modules.soul.goals.commitment import edit_state, is_overdue, read_state
from modules.soul.goals.goals import UNATTENDED, get_goal_store

ACTOR = "operator"
_ENDED = ("completed", "abandoned")


def _question_lines(question: dict, rounds: int) -> list:
    return [f"  unknown: {question['unknown']}",
            f"  budget: {rounds} of {question['rounds']} rounds, "
            f"{question.get('used', 0)} of {question['requests']} requests"]


def _describe(goal: dict, focus: str, held: str = "", rather: str = "") -> list:
    flags = [f"[{goal['status']}]", f"origin {goal.get('origin', 'user')}",
             f"priority {goal.get('priority', 3)}"]
    if goal.get("paused"):
        flags.append("PAUSED")
    if goal["goal_id"] == focus:
        flags.append("FOCUS")
    if goal.get("deadline"):
        flags.append(f"deadline {goal['deadline']}" + (" OVERDUE" if is_overdue(goal) else ""))
    lines = [f"{goal['goal_id']}  {' '.join(flags)}{local_mark.label(goal)}", f"  {goal['title']}"]
    cause = goal.get("cause")
    if cause:
        why = f" ({cause['why']})" if cause.get("why") else ""
        lines.append(f"  cause: {cause['kind']} {cause['subject']}{why}")
    if held:
        lines.append(f"  ranked lower: {held}")
    if rather:
        lines.append(f"  she would rather {' '.join(rather.split())}")
    if goal.get("question"):
        lines += _question_lines(goal["question"], (goal.get("checkpoint") or {}).get("rounds", 0))
    if goal.get("worth"):
        lines.append(f"  {worth.sentence(goal['worth'])}")
    lines += [f"  {line}" for line in step_edits.lines(goal)]
    checkpoint = goal.get("checkpoint")
    if checkpoint:
        lines.append(f"  checkpoint: {checkpoint.get('rounds', 0)} round(s); tools that ran: "
                     f"{', '.join(checkpoint.get('tools') or []) or 'none'}")
        if checkpoint.get("inference"):
            lines.append(f"  her inference: {' '.join(checkpoint['inference'].split())}")
    return lines


def listing(character_id: str) -> list:
    goals = get_goal_store(character_id).list_active(limit=None)
    focus = read_state(character_id)["focus"]
    held = outlook.held_back(character_id)
    rather = outlook.would_rather(character_id)
    return [line for goal in goals
            for line in _describe(goal, focus, held.get(goal["goal_id"], ""),
                                  rather.get(goal["goal_id"], ""))] or ["No open goals."]


def _focus(store, state: dict, goal: dict, reason: str) -> str:
    if goal.get("template") == "home-novelty":
        raise ValueError("That goal lives in her simulated home; no round works on it.")
    if goal.get("person_id") not in UNATTENDED:
        raise ValueError("That goal belongs to another person; she does not work on it by herself.")
    state["focus"] = goal["goal_id"]
    state["resting"].pop(goal["goal_id"], None)
    waits = " It is paused or blocked, so it goes first once it is not." if (
        goal.get("paused") or goal["status"] not in ("active", "proposed")) else ""
    return f"Focused on {goal['goal_id']}.{waits}"


def _pause(store, state: dict, goal: dict, reason: str) -> str:
    store.set_fields(goal["goal_id"], audit_actor=ACTOR, paused=True,
                     paused_at=datetime.now().isoformat(timespec="microseconds"))
    return f"Paused {goal['goal_id']}."


def _resume(store, state: dict, goal: dict, reason: str) -> str:
    store.set_fields(goal["goal_id"], audit_actor=ACTOR, paused=False)
    state["resting"].pop(goal["goal_id"], None)
    return f"Resumed {goal['goal_id']}."


def _drop(store, state: dict, goal: dict, reason: str) -> str:
    if not reason.strip():
        raise ValueError("A reason is required.")
    store.abandon_goal(goal["goal_id"], reason.strip(), audit_actor=ACTOR)
    if state["focus"] == goal["goal_id"]:
        state["focus"] = ""
    rejected = _reject_actions(store.character_id, goal["goal_id"])
    return f"Dropped {goal['goal_id']}." + (f" {rejected} waiting action(s) for it rejected." if rejected else "")


def _reject_actions(character_id: str, goal_id: str) -> int:
    proposals = get_action_proposal_store(character_id)
    waiting = [p["id"] for p in proposals.list_pending(limit=sys.maxsize) if p.get("goal_id") == goal_id]
    return sum(proposals.reject(pid, actor=ACTOR, decision="its goal was dropped") is not None for pid in waiting)


_ACTIONS = {"focus": _focus, "pause": _pause, "resume": _resume, "drop": _drop}


def apply(character_id: str, action: str, goal_id: str = "", reason: str = "") -> str:
    """Do one operator action and say what happened; ValueError says why not."""
    store = get_goal_store(character_id)
    with edit_state(character_id) as state:
        if action == "unfocus":
            state["focus"] = ""
            audit_log.note("goal.unfocus", actor=ACTOR)
            return "No goal is focused."
        goal = store.get_goal(goal_id)
        if goal is None or goal["status"] in _ENDED:
            raise ValueError(f"No open goal with id '{goal_id}'.")
        said = _ACTIONS[action](store, state, goal, reason)
    audit_log.note(f"goal.{action}", goal_id, actor=ACTOR)
    return said
