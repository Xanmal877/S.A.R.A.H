"""What the runtime records about one autonomous round on a goal (#94)."""

from modules import operator_stop
from modules.soul.goals import own_goals
from modules.soul.goals.goals import get_goal_store

_FAILED = ("Error", operator_stop.PREFIX)


def watch_results(orchestrator) -> list:
    """Collect the names of the tools whose run in this request did not report an error."""
    succeeded = []
    run = orchestrator._execute_gated

    async def watched(tool_name, args, proposal_id):
        before = len(orchestrator.tools_run)
        result = await run(tool_name, args, proposal_id)
        if len(orchestrator.tools_run) > before and not str(result).startswith(_FAILED):
            succeeded.append(tool_name)
        return result

    orchestrator._execute_gated = watched
    return succeeded


def finish_round(character_id: str, selected: dict, *, succeeded: list, mental_state=None) -> None:
    store = get_goal_store(character_id)
    goal = store.get_goal(selected["goal_id"])
    if goal is None or goal.get("paused"):
        return
    rounds = (goal.get("checkpoint") or {}).get("rounds", 0) + 1
    if store.set_fields(goal["goal_id"], checkpoint={"rounds": rounds}) is None:
        return
    own_goals.settle(character_id, goal, succeeded, rounds, mental_state)
