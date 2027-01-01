"""The operator's controls over goals (#94): list, focus, pause, resume, drop, done, under, out."""

from datetime import datetime, timedelta
import sys

from modules import audit_log, edits
from modules.memory import local_mark
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import family, outlook, own_goals, seen, step_edits, word, worth
from modules.soul.goals.commitment import edit_state, is_overdue, read_state
from modules.soul.goals.goals import UNATTENDED, get_goal_store
from modules.soul.goals.steps import all_finished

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
        flags.append(f"PAUSED with {goal['paused_by']}" if goal.get("paused_by") else "PAUSED")
    if seen.revision(goal):
        flags.append(f"revision {seen.revision(goal)}")
    if goal["goal_id"] == focus:
        flags.append("FOCUS")
    if goal.get("deadline"):
        flags.append(f"deadline {goal['deadline']}" + (" OVERDUE" if is_overdue(goal) else ""))
    lines = [f"{goal['goal_id']}  {' '.join(flags)}{local_mark.label(goal)}", f"  {goal['title']}"]
    if said := word.label(goal):
        lines.append(f"  her answer: {said}")
    if goal.get("parent"):
        lines.append(f"  under: {goal['parent']}")
    if goal.get("parts"):
        lines.append(f"  {family.progress(goal)}")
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
    if said := ready(goal):
        lines.append(f"  {said}")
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
    lines = [line for goal in goals
             for line in _describe(goal, focus, held.get(goal["goal_id"], ""),
                                   rather.get(goal["goal_id"], ""))]
    return (lines or ["No open goals."]) + _ended_questions(character_id)


def _ended_questions(character_id: str) -> list:
    """Her questions of the last day that were answered or used up their budget (#159)."""
    since = (datetime.now() - timedelta(days=1)).isoformat()
    ended = [g for g in get_goal_store(character_id).list_goals()
             if g["status"] in _ENDED and (g.get("question") or {}).get("end")
             and g["question"].get("at", "") > since]
    return [line for g in sorted(ended, key=lambda g: g["question"]["at"])
            for line in (f"{g['goal_id']}  [{g['status']}] {g['title']}{local_mark.label(g)}",
                         f"  {g['question']['end']} (goals why {g['goal_id']})")]


def why(character_id: str, goal_id: str) -> list:
    """Why she asks or asked this, and how it ended."""
    goals = {g["goal_id"]: g for g in get_goal_store(character_id).list_goals()}
    goal = goals.get(goal_id)
    if goal is None:
        raise ValueError(f"No goal with id '{goal_id}'.")
    question, template = goal.get("question"), own_goals.template_of(goal)
    if not question or not template:
        return [f"{goal_id} is not a question of hers."]
    others = {key: g for key, g in goals.items() if key != goal_id}
    cause = goal.get("cause") or {"kind": "drive"}
    lines = [f"{goal_id}  [{goal['status']}] {goal['title']}{local_mark.label(goal)}",
             *_question_lines(question, (goal.get("checkpoint") or {}).get("rounds", 0))]
    if goal.get("worth"):
        lines.append(f"  when she chose it, {worth.sentence(goal['worth'])}")
    lines += ["  possible answers:", *worth.explain(others, template, cause, datetime.now())]
    end = question.get("end") or (goal.get("blockers") or ["not ended yet"])[-1]
    return [*lines, f"  {end}"]


def _focus(store, state: dict, goal: dict, reason: str) -> str:
    if goal.get("template") == "home-novelty":
        raise ValueError("That goal lives in her simulated home; no round works on it.")
    if goal.get("person_id") not in UNATTENDED:
        raise ValueError("That goal belongs to another person; she does not work on it by herself.")
    if goal.get("parts"):
        raise ValueError("That goal is worked on through the goals under it; focus one of those.")
    state["focus"] = goal["goal_id"]
    if goal.get("origin") != "self":  # his firm order is her yes, at once
        store.set_fields(goal["goal_id"], word=word.given("yes", "he made it an order"))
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
    family.settle(store, goal["goal_id"])
    holder = (store.get_goal(goal["goal_id"]) or {}).get("paused_by")
    still = f" It stays paused while {holder} is paused." if holder else ""
    return f"Resumed {goal['goal_id']}.{still}"


def _drop(store, state: dict, goal: dict, reason: str, with_children: bool = False) -> str:
    if not reason.strip():
        raise ValueError("A reason is required.")
    goal_id = goal["goal_id"]
    children = [g["goal_id"] for g in store.list_active(limit=None) if g.get("parent") == goal_id]
    rejected = 0
    # The parent first: that lets its children go, so none of them closes it on the way.
    for number in [goal_id, *(children if with_children else [])]:
        store.abandon_goal(number, reason.strip(), audit_actor=ACTOR)
        if state["focus"] == number:
            state["focus"] = ""
        rejected += _reject_actions(store.character_id, number)
    said = [f"Dropped {goal_id}."]
    if children:
        said.append(f"Dropped the {len(children)} goal(s) under it too." if with_children
                    else f"The {len(children)} goal(s) under it go on by themselves.")
    if rejected:
        said.append(f"{rejected} waiting action(s) for it rejected.")
    return " ".join(said)


def _done(store, state: dict, goal: dict, reason: str) -> str:
    goal_id = goal["goal_id"]
    if store.complete_goal(goal_id, reason.strip() or "The owner marked it done.", audit_actor=ACTOR) is None:
        raise ValueError("A goal under it is still open; finish or drop that one first.")
    if state["focus"] == goal_id:
        state["focus"] = ""
    rejected = _reject_actions(store.character_id, goal_id)
    return f"Marked {goal_id} done." + (f" {rejected} waiting action(s) for it rejected." if rejected else "")


def ready(goal: dict) -> str:
    """What to say of a goal of a person's once every step of it is finished."""
    if goal.get("origin") == "self" or not all_finished(goal.get("steps") or []):
        return ""
    return f"every step is finished; if it is done: goals done {goal['goal_id']}"


def _under(store, state: dict, goal: dict, reason: str, parent: str = "") -> str:
    family.under(store, goal["goal_id"], parent, ACTOR)
    if state["focus"] == parent:
        state["focus"] = ""
    return f"Put {goal['goal_id']} under {parent}."


def _out(store, state: dict, goal: dict, reason: str) -> str:
    return f"Took {goal['goal_id']} out of {family.take_out(store, goal['goal_id'], ACTOR)}."


def _reject_actions(character_id: str, goal_id: str) -> int:
    proposals = get_action_proposal_store(character_id)
    waiting = [p["id"] for p in proposals.list_pending(limit=sys.maxsize) if p.get("goal_id") == goal_id]
    return sum(proposals.reject(pid, actor=ACTOR, decision="its goal has ended") is not None for pid in waiting)


_ACTIONS = {"focus": _focus, "pause": _pause, "resume": _resume, "drop": _drop, "done": _done,
            "under": _under, "out": _out}


def apply(character_id: str, action: str, goal_id: str = "", reason: str = "", revision: int = None,
          focused: str = None, **given) -> str:
    """Do one operator action and say what happened; ValueError says why not."""
    store = get_goal_store(character_id)
    with edit_state(character_id) as state:
        if focused is not None and action in ("focus", "unfocus"):
            edits.unchanged((0, focused), (0, state["focus"]), goal_id or "no focus")
        if action == "unfocus":
            state["focus"] = ""
            audit_log.note("goal.unfocus", actor=ACTOR)
            return "No goal is focused."
        goal = store.get_goal(goal_id)
        seen.check(goal, action, revision)
        if goal is None or goal["status"] in _ENDED:
            raise ValueError(f"No open goal with id '{goal_id}'.")
        with seen.expecting(goal_id, action, revision):
            said = _ACTIONS[action](store, state, goal, reason, **given)
    audit_log.note(f"goal.{action}", goal_id, actor=ACTOR)
    return said
