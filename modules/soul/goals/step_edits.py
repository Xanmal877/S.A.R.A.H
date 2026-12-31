"""Who changes a goal's steps: the operator, and her proposals from a round's answer (#130)."""

import json
import logging

from modules import audit_log
from modules.soul.goals import own_goals, steps
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import get_goal_store

logger = logging.getLogger("GoalSteps")

ACTOR = "operator"
BLOCKER = "needs you at step "
PROPOSAL = "STEPS:"


def _numbered(goal: dict, number) -> dict:
    step = next((s for s in goal["steps"] if s["id"] == number), None)
    if step is None:
        raise ValueError(f"That goal has no step {number}.")
    return step


def _add(goal: dict, text="", after=(), check=None, **_) -> str:
    number = max((s["id"] for s in goal["steps"]), default=0) + 1
    goal["steps"] = steps.validate([*goal["steps"], steps.new_step(number, text, after, check)])
    return f"Added step {number}."


def _settle_step(state: str, said: str):
    def change(goal: dict, number=None, **_) -> str:
        step = _numbered(goal, number)
        step.update(state=state, failures=0, reason="")
        step.pop("proposed", None)
        return f"{said} step {number}."
    return change


def _remove(goal: dict, number=None, **_) -> str:
    goal["steps"].remove(_numbered(goal, number))
    for step in goal["steps"]:
        step["after"] = [n for n in step["after"] if n != number]
    return f"Removed step {number}."


def _move(goal: dict, number=None, position=None, **_) -> str:
    step = _numbered(goal, number)
    if not 1 <= position <= len(goal["steps"]):
        raise ValueError(f"Positions run from 1 to {len(goal['steps'])}.")
    goal["steps"].remove(step)
    goal["steps"].insert(position - 1, step)
    return f"Moved step {number} to position {position}."


def _accept(goal: dict, **_) -> str:
    waiting = [step for step in goal["steps"] if step.pop("proposed", None)]
    if not waiting:
        raise ValueError("No proposed steps wait on that goal.")
    return f"Accepted {len(waiting)} step(s)."


_CHANGES = {"add": _add, "tick": _settle_step("done", "Ticked"), "skip": _settle_step("skipped", "Skipped"),
            "retry": _settle_step("open", "Reopened"), "remove": _remove, "move": _move, "accept": _accept}


def _unblock(goal: dict) -> None:
    ours = [b for b in goal["blockers"] if b.startswith(BLOCKER)]
    if ours and not any(s["failures"] >= steps.MAX_FAILURES and s["state"] not in steps.FINISHED
                        for s in goal["steps"]):
        goal["blockers"] = [b for b in goal["blockers"] if b not in ours]
        if goal["status"] == "blocked" and not goal["blockers"]:
            goal["status"] = "active"


def apply(character_id: str, action: str, goal_id: str, **given) -> str:
    """One operator change to a goal's steps; ValueError says why not."""
    said = []

    def change(goal):
        said.append(_CHANGES[action](goal, **given))
        _unblock(goal)

    with edit_state(character_id) as state:
        if get_goal_store(character_id).edit_steps(goal_id, change, audit_actor=ACTOR) is None:
            raise ValueError(f"No open goal with id '{goal_id}'.")
        state["resting"].pop(goal_id, None)
    audit_log.note(f"goal.step_{action}", goal_id, actor=ACTOR)
    return said[0]


def lines(goal: dict) -> list:
    rows = goal.get("steps") or []
    return [steps.progress(rows), *map(steps.line, rows)] if rows else []


def listing(character_id: str, goal_id: str) -> list:
    goal = get_goal_store(character_id).get_goal(goal_id)
    if goal is None:
        raise ValueError(f"No goal with id '{goal_id}'.")
    return lines(goal) or ["No steps."]


def _value(text: str):
    try:
        value = json.loads(text)
    except ValueError:
        return text
    return value if isinstance(value, (int, float)) else text


def given_on_command_line(args) -> dict:
    after = [int(n) for n in (getattr(args, "after", None) or "").split(",") if n.strip()]
    check = None
    if getattr(args, "tool", None):
        check = {"tool": args.tool, "args": json.loads(args.args or "{}"), "path": args.path or "",
                 "want": args.want, "value": _value(args.value or "")}
    return {"text": getattr(args, "text", ""), "after": after, "check": check,
            "number": getattr(args, "number", None), "position": getattr(args, "position", None)}


def add_commands(actions) -> None:
    """`sarah_ctl.py goals steps ...`."""
    parser = actions.add_parser("steps", help="the checked steps of a goal")
    subs = parser.add_subparsers(dest="step_action", required=True)
    for name, text in (("list", "show the steps"), ("add", "add a step"), ("tick", "mark a step done"),
                       ("skip", "a step is not needed"), ("retry", "let her try a step again"),
                       ("remove", "delete a step"), ("move", "reorder a step"),
                       ("accept", "accept the steps she proposed")):
        sub = subs.add_parser(name, help=text)
        sub.add_argument("goal_id")
        if name in ("tick", "skip", "retry", "remove", "move"):
            sub.add_argument("number", type=int)
        if name == "move":
            sub.add_argument("position", type=int)
        if name == "add":
            sub.add_argument("text")
            sub.add_argument("--after", help="step numbers it waits for, like 1,2")
            sub.add_argument("--tool", help="read-only tool that checks it; without it you tick it")
            sub.add_argument("--args", help="the tool's arguments as JSON")
            sub.add_argument("--path", help="field of a structured result, like memory.percent")
            sub.add_argument("--want", default="contains", choices=steps.WANTS)
            sub.add_argument("--value", help="what the result must have")


def _proposal_in(response: str) -> list:
    line = next((x for x in reversed(response.splitlines()) if x.startswith(PROPOSAL)), None)
    if line is None:
        return []
    rows = json.loads(line[len(PROPOSAL):])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Steps are a list of objects.")
    return rows


def without_proposal(response: str) -> str:
    """Her answer as she would say it: the line with the steps is for the runtime."""
    said = "\n".join(x for x in response.splitlines() if not x.startswith(PROPOSAL)).strip()
    return said or "I wrote down steps for this goal."


def _proposed_steps(rows: list, hers: bool, local_model: bool) -> list:
    from modules.tools.tool_orchestrator import LOCAL_ONLY_TOOLS
    built = [steps.new_step(number, row.get("text", ""), row.get("after") or (), row.get("check"),
                            proposed=not hers) for number, row in enumerate(rows, 1)]
    # A cloud model must not learn what local data holds by asking whether it matches.
    if not local_model and any(isinstance(s["check"], dict) and s["check"]["tool"] in LOCAL_ONLY_TOOLS
                               for s in built):
        raise ValueError("A check reads data that stays on this computer.")
    return steps.validate(built)


def take_proposal(character_id: str, goal_id: str, response: str, local_model: bool) -> None:
    """A goal without steps gets the ones she wrote: her own at once, his after he accepts."""
    try:
        rows = _proposal_in(response)
        if not rows:
            return
        store = get_goal_store(character_id)
        goal = store.get_goal(goal_id) or {}
        if goal.get("steps"):
            return
        hers = goal.get("origin") == own_goals.SELF
        built = _proposed_steps(rows, hers, local_model)
        store.edit_steps(goal_id, lambda g: g.update(steps=built), audit_actor=own_goals.SELF)
    except (ValueError, TypeError, RecursionError) as e:
        logger.warning("Refused her proposed steps: %s", e)
