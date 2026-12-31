"""What a routine may do, as a closed list: nothing here needs an approval."""

from modules import briefing
from modules.context import character_scope
from modules.redaction import redact
from modules.soul.goals import steps
from modules.soul.goals.goals import UNATTENDED, get_goal_store
from modules.tools.executor import executor

# Read-only and about this machine: none reads memory, people, files, logs, clipboard or screen,
# so a kept summary quotes nothing that forgetting would have to reach.
TOOLS = ("get_system_info", "check_machine", "search_packages", "service_status", "list_failed_services",
         "list_containers", "list_images", "list_media_players", "media_status")
WIDTH = 200

class Failed(Exception):
    """This try did not work; its text is safe to keep."""


class Busy(Exception):
    """Something else is thinking: ask again shortly, without counting a try."""


def bounded(text, width=WIDTH) -> str:
    text = " ".join(redact(str(text)).split())
    return text if len(text) <= width else text[:width - 3] + "..."


def _checked_tool(task: dict) -> dict:
    tool, compare = task.get("tool"), task.get("want") is not None
    if tool not in TOOLS:
        raise ValueError(f"a routine may use one of {', '.join(TOOLS)}, not {tool!r}")
    check = steps._checked_check({
        "tool": tool, "args": task.get("args") or {}, "path": task.get("path", ""),
        "want": task["want"] if compare else "contains", "value": task.get("value") if compare else "-"})
    kept = ("tool", "args", "path", "want", "value") if compare else ("tool", "args")
    return {"kind": "tool", **{key: check[key] for key in kept}}


def _checked_goal(character, goal_id) -> dict:
    goal = get_goal_store(character).get_goal(str(goal_id))
    if goal is None or goal.get("person_id") not in UNATTENDED or goal.get("origin") == "self":
        raise ValueError(f"{str(goal_id)[:60]!r} is not one of your goals")
    if goal["status"] in ("completed", "abandoned"):
        raise ValueError("that goal has ended")
    return {"kind": "goal", "goal": goal["goal_id"]}


def checked(character, task: dict) -> dict:
    kind = task.get("kind")
    if kind == "tool":
        return _checked_tool(task)
    if kind == "goal":
        return _checked_goal(character, task.get("goal"))
    if kind in ("digest", "briefing"):
        return {"kind": kind}
    raise ValueError("a task is a tool, the digest, the briefing or a round on a goal")


def describe(task: dict) -> str:
    if task["kind"] == "goal":
        return f"one round on {task['goal']}"
    if task["kind"] != "tool":
        return f"the {task['kind']}"
    args = ", ".join(f"{k}={v}" for k, v in task["args"].items())
    wanted = f", expecting {task['path'] or 'result'} {task['want']} {task['value']!r}" if "want" in task else ""
    return f"{task['tool']}({args}){wanted}"


async def run_tool(character, task, guard, budget) -> dict:
    name = task["tool"]
    if name not in TOOLS:  # the file can be edited; what runs unasked cannot
        raise Failed(f"a routine may not use {bounded(name, 40)}")
    with character_scope(character, None):
        result = await guard.tool(name, executor.execute(name, timeout_s=budget, **task["args"]))
    if isinstance(result, str) and result.startswith(("Error", "Refused", "Stopped by operator: ")):
        raise Failed(bounded(result))
    if "want" not in task:
        return {"result": bounded(result)}
    passed, why = steps.judge(task, result)
    return {"result": "as expected" if passed else bounded(why), "quiet": passed}


def report(character, kind, now, history) -> dict:
    """What is kept is a count; the words, which can quote a goal or the inbox, only go to him."""
    if kind == "briefing":
        lines = briefing.build(character, now)
        return {"result": f"briefing of {len(lines)} line(s): sarah_ctl.py brief",
                "message": briefing.notice(character, now)}
    from modules import digest  # it reads the routines, which read this module
    text = digest.build(character, history, now.date())
    counts = [line for line in text.splitlines()[1:] if not line.startswith(" ")]
    return {"result": f"digest of {len(counts)} part(s): sarah_ctl.py digest",
            "message": bounded("; ".join(counts), 300)}
