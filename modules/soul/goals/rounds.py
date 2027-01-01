"""What the runtime records about one autonomous round on a goal (#94)."""

import json
from datetime import datetime

from modules import operator_stop
from modules.memory import local_mark
from modules.redaction import redact
from modules.soul.goals import own_goals, step_edits, step_rounds
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import get_goal_store

CHECKPOINT_LIMIT = 600
INFERENCE_LIMIT = 300
_FAILED = ("Error", operator_stop.PREFIX)


class Results(list):
    """The tools that succeeded, with their arguments, and how many model requests the round asked."""
    def __init__(self, calls=()):
        super().__init__(tool for tool, _ in calls)
        self.requests, self.calls = 0, list(calls)
        self.results = []  # what each call returned, for the question's reader (#159)


def watch_results(orchestrator) -> Results:
    """Collect the names of the tools whose run in this request did not report an error."""
    succeeded = Results()
    build = orchestrator._build_prompt

    def counted(messages):
        succeeded.requests += 1
        return build(messages)

    orchestrator._build_prompt = counted
    run = orchestrator._execute_gated

    async def watched(tool_name, args, proposal_id):
        before = len(orchestrator.tools_run)
        result = await run(tool_name, args, proposal_id)
        if len(orchestrator.tools_run) > before and not str(result).startswith(_FAILED):
            succeeded.append(tool_name)
            succeeded.calls.append((tool_name, args))
            succeeded.results.append(result)
        return result

    orchestrator._execute_gated = watched
    return succeeded


def _size(checkpoint: dict) -> int:
    return len(json.dumps(checkpoint, ensure_ascii=False))


def _checkpoint(before: dict, ran: list, response: str, local: bool) -> dict:
    checkpoint = {"rounds": before.get("rounds", 0) + 1,
                  "tools": sorted({*before.get("tools", []), *ran}),
                  "inference": redact(response).strip()[:INFERENCE_LIMIT], "local": local}
    if local_mark.on() or before.get(local_mark.FIELD):
        checkpoint[local_mark.FIELD] = True
    while _size(checkpoint) > CHECKPOINT_LIMIT and checkpoint["inference"]:
        checkpoint["inference"] = checkpoint["inference"][:-(_size(checkpoint) - CHECKPOINT_LIMIT)]
    while _size(checkpoint) > CHECKPOINT_LIMIT and checkpoint["tools"]:
        checkpoint["tools"].pop()
    return checkpoint


def _interrupted(goal: dict, decision: dict, focus: str) -> bool:
    """Paused, ended or displaced by a focus while the round ran."""
    if goal is None or goal["status"] in ("completed", "abandoned") or goal.get("paused"):
        return True
    if goal.get("paused_at", "") >= decision.get("started", "~"):
        return True
    return focus not in ("", goal["goal_id"], decision.get("focus", ""))


def finish_round(character_id: str, decision: dict, *, response: str, ran: list, succeeded: list,
                 local: bool = True, mental_state=None) -> None:
    store = get_goal_store(character_id)
    # The operator's controls take the same lock, so none lands halfway through.
    with edit_state(character_id) as state:
        goal = store.get_goal(decision["selected"]["goal_id"])
        if _interrupted(goal, decision, state["focus"]):
            return
        checkpoint = _checkpoint(goal.get("checkpoint") or {}, ran, step_edits.without_proposal(response), local)
        if store.set_fields(goal["goal_id"], checkpoint=checkpoint) is None:
            return
        kept = {k: v for k, v in state.get("done", {}).items() if store.get_goal(k)}
        state["done"] = {**kept, goal["goal_id"]: datetime.now().isoformat(timespec="microseconds")}
        if decision.get("step") is None:
            step_edits.take_proposal(character_id, goal["goal_id"], response, local)
        else:
            step_rounds.record(character_id, goal["goal_id"], decision["step"], decision.get("verdict"))
        goal = store.get_goal(goal["goal_id"])
        own_goals.settle(character_id, goal, succeeded, checkpoint["rounds"], mental_state)


def cancel_round(character_id: str, decision: dict, why: str, finished: list, running: list,
                 local: bool = True) -> None:
    """Keep where a cancelled round was, so the next one starts there."""
    store = get_goal_store(character_id)
    with edit_state(character_id):
        goal = store.get_goal(decision["selected"]["goal_id"])
        if goal is None or goal["status"] in ("completed", "abandoned"):
            return
        before = goal.get("checkpoint") or {}
        step = next((s for s in goal.get("steps") or [] if s["id"] == decision.get("step")), None)
        checkpoint = _checkpoint(before, finished, before.get("inference", ""), before.get("local", local))
        checkpoint["rounds"] -= 1
        at = (step["text"] if step else goal.get("next_action") or goal["title"])[:120]
        checkpoint["cancelled"] = {"why": why, "next": at, "running": sorted(set(running))}
        while _size(checkpoint) > CHECKPOINT_LIMIT and checkpoint["inference"]:
            checkpoint["inference"] = checkpoint["inference"][:-(_size(checkpoint) - CHECKPOINT_LIMIT)]
        store.set_fields(goal["goal_id"], checkpoint=checkpoint)


def late_tool(character_id: str, goal_id: str, tool: str) -> None:
    """A tool that outlived its cancelled round finished: note it, so it is not run again."""
    store = get_goal_store(character_id)
    with edit_state(character_id):
        checkpoint = (store.get_goal(goal_id) or {}).get("checkpoint") or {}
        cancelled = checkpoint.get("cancelled")
        if cancelled and tool in cancelled["running"]:
            cancelled["running"].remove(tool)
            checkpoint["tools"] = sorted({*checkpoint["tools"], tool})
            store.set_fields(goal_id, checkpoint=checkpoint)


def _cancelled_lines(cancelled: dict) -> list:
    running = f"; still running then: {', '.join(cancelled['running'])}" if cancelled["running"] else ""
    return [f"the last round was cancelled ({cancelled['why']}){running}",
            f"we were at: {cancelled['next']}"]


def focus_lines(character_id: str, goal_id: str, local_model: bool) -> str:
    """What the [SELECTED GOAL] block adds about this goal's aim and earlier rounds."""
    goal = get_goal_store(character_id).get_goal(goal_id) or {}
    if goal.get(local_mark.FIELD) and not local_model:
        return ""
    lines = []
    if goal.get("desired_outcome"):
        lines.append(f"wanted: {goal['desired_outcome']}")
        if goal.get("next_action"):
            lines.append(f"next: {goal['next_action']}")
    if goal:
        lines += step_rounds.lines(goal)
    done = goal.get("checkpoint") or {}
    if done:
        lines.append(f"already done: {done.get('rounds', 0)} round(s); tools that ran: "
                     f"{', '.join(done.get('tools') or []) or 'none'}")
        # Words written by a local model stay away from a cloud one (#37).
        if done.get("inference") and (local_model or done.get("local") is False):
            lines.append(f"your earlier inference (not verified): {done['inference']}")
        if done.get("cancelled"):
            lines += _cancelled_lines(done["cancelled"])
        lines.append("do not repeat what is already answered")
    return "".join(f"\n{line}" for line in lines)
