"""A round's work on one step (#130): begin it, ask its check, record what the check said."""

import sys

from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import own_goals, steps
from modules.soul.goals.goals import get_goal_store
from modules.soul.goals.step_edits import BLOCKER, PROPOSAL


def _find(goal: dict, number):
    return next((s for s in (goal or {}).get("steps") or [] if s["id"] == number), None)


def begin(character_id: str, goal_id: str):
    """The number of the step this round works on, or None."""
    store = get_goal_store(character_id)
    goal = store.get_goal(goal_id) or {}
    if goal.get("status") == "blocked" or goal.get("paused"):
        return None
    step = steps.workable(goal.get("steps") or [])
    if step is None:
        return None
    if step["state"] != "doing":
        store.edit_steps(goal_id, lambda g: _find(g, step["id"]).update(state="doing"),
                         audit_actor=own_goals.SELF)
    return step["id"]


def lines(goal: dict) -> list:
    """What the [SELECTED GOAL] block says about steps."""
    if not goal.get("steps"):
        return [f"if this goal needs several steps, you may end your answer with one line: {PROPOSAL} "
                '[{"text": "...", "after": [1], "check": "owner" or {"tool": "a read-only tool", '
                '"args": {}, "path": "", "want": "contains", "value": "..."}}]']
    step = steps.workable(goal["steps"])
    said = [f"steps: {steps.progress(goal['steps'])}"]
    if step:
        said.append(f"this round is about step {steps.line(step)}")
        said.append("the runtime checks a step; saying it is done does not finish it")
    return said


async def check(character_id: str, decision: dict, local_model: bool):
    """(check asked, passed, why not) for the round's step, or None."""
    number = decision.get("step")
    if number is None:
        return None
    step = _find(get_goal_store(character_id).get_goal(decision["selected"]["goal_id"]), number)
    if step is None or step["check"] == steps.OWNER or step["state"] in steps.FINISHED:
        return None
    verdict = await steps.run_check(character_id, step["check"], local_model)
    return None if verdict is None else (step["check"], *verdict)


def _waits_for_approval(character_id: str, goal_id: str) -> bool:
    waiting = get_action_proposal_store(character_id).list_pending(limit=sys.maxsize)
    return any(p.get("goal_id") == goal_id for p in waiting)


def record(character_id: str, goal_id: str, number: int, verdict) -> None:
    if verdict is None:
        return
    asked, passed, why = verdict
    store = get_goal_store(character_id)
    step = _find(store.get_goal(goal_id), number)
    # The operator may have ticked, removed or replaced it meanwhile.
    if step is None or step["check"] != asked or step["state"] in steps.FINISHED:
        return
    if not passed and _waits_for_approval(character_id, goal_id):
        return
    failures = step["failures"] + (not passed)
    state = "done" if passed else "failed"
    store.edit_steps(goal_id, lambda g: _find(g, number).update(state=state, failures=failures, reason=why),
                     audit_actor=own_goals.SELF)
    if failures >= steps.MAX_FAILURES and not passed:
        store.mark_blocked(goal_id, f"{BLOCKER}{number} ({step['text']}): {why}", audit_actor=own_goals.SELF)
