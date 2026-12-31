"""Checked steps of a goal (#130). A step is done when its check passed or the owner ticked it."""

import json

from modules import operator_stop
from modules.context import character_scope
from modules.memory import local_mark
from modules.system import check_machine
from modules.soul.action_proposals.action_proposals import READONLY_TOOLS
from modules.tools.executor import ToolTimeout, executor

MAX_STEPS = 12
MAX_TEXT = 200
MAX_FAILURES = 2
FINISHED = ("done", "skipped")
OWNER = "owner"
WANTS = ("equals", "contains", "lacks", "below", "above")


def _checked_check(check):
    if check in (None, OWNER):
        return OWNER
    if not isinstance(check, dict) or check.keys() - {"tool", "args", "path", "want", "value"}:
        raise ValueError("A check is \"owner\" or a tool with args, path, want and value.")
    tool, args = check.get("tool"), check.get("args") or {}
    if tool not in READONLY_TOOLS or str(tool).startswith("browser_"):
        raise ValueError(f"A check may only use a read-only tool, not {tool!r}.")
    if check_machine.private(tool, args):
        raise ValueError("A check runs unattended, so it may not look at folder names.")
    want, value = check.get("want", "contains"), check.get("value")
    if want not in WANTS or not isinstance(value, (str, int, float)):
        raise ValueError(f"A check wants one of {', '.join(WANTS)} and a plain value.")
    if want in ("below", "above") and not isinstance(value, (int, float)):
        raise ValueError(f"'{want}' needs a number.")
    if want in ("contains", "lacks") and not str(value).strip():
        raise ValueError(f"'{want}' needs some text.")
    if not isinstance(args, dict) or not isinstance(check.get("path", ""), str):
        raise ValueError("A check's args are an object and its path is text.")
    if not {"self", "_tool_name", "timeout_s"}.isdisjoint(args):
        raise ValueError("A check cannot set the runtime's own arguments.")
    return {"tool": tool, "args": args, "path": check.get("path", ""), "want": want, "value": value}


def new_step(number: int, text, after=(), check=OWNER, proposed: bool = False) -> dict:
    text = " ".join(str(text).split())
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"A step needs a text of at most {MAX_TEXT} characters.")
    if not isinstance(after, (list, tuple)) or not all(type(n) is int for n in after):
        raise ValueError("A step waits for step numbers.")
    step = {"id": number, "text": text, "state": "open", "after": sorted(set(after)),
            "check": _checked_check(check), "failures": 0, "reason": ""}
    if proposed:
        step["proposed"] = True
    return step


def validate(steps: list) -> list:
    """Refuse too many steps, an unknown step waited for, or a circle."""
    if len(steps) > MAX_STEPS:
        raise ValueError(f"A goal holds at most {MAX_STEPS} steps.")
    waits = {step["id"]: set(step["after"]) for step in steps}
    missing = sorted(set().union(*waits.values(), set()) - waits.keys())
    if missing:
        raise ValueError(f"There is no step {missing[0]} to wait for.")
    while waits:
        free = [number for number, after in waits.items() if not after & waits.keys()]
        if not free:
            raise ValueError(f"Steps {', '.join(map(str, sorted(waits)))} wait for each other in a circle.")
        for number in free:
            del waits[number]
    return steps


def workable(steps: list):
    """The first step a round may work on, or None."""
    finished = {step["id"] for step in steps if step["state"] in FINISHED}
    return next((step for step in steps if step["state"] not in FINISHED and not step.get("proposed")
                 and step["failures"] < MAX_FAILURES and set(step["after"]) <= finished), None)


def all_finished(steps: list) -> bool:
    return bool(steps) and all(step["state"] in FINISHED for step in steps)


def progress(steps: list) -> str:
    return f"{sum(step['state'] in FINISHED for step in steps)} of {len(steps)} steps done"


def how_checked(step: dict) -> str:
    check = step["check"]
    if check == OWNER:
        return "the owner says so"
    where = f" {check['path']}" if check["path"] else ""
    args = f" {json.dumps(check['args'], sort_keys=True)}" if check["args"] else ""
    return f"{check['tool']}{args}:{where} {check['want']} {check['value']!r}"


def line(step: dict) -> str:
    after = f" (after {', '.join(map(str, step['after']))})" if step["after"] else ""
    state = "proposed, waits for you" if step.get("proposed") else step["state"]
    reason = f" - {step['reason']}" if step["reason"] else ""
    return f"{step['id']}. [{state}] {step['text']}{after} [{how_checked(step)}]{reason}"


def plain(step: dict, finished=()) -> str:
    """The step for the panel, without tool names."""
    waits = [str(number) for number in step["after"] if number not in finished]
    if step.get("proposed"):
        state = "her proposal, waits for you"
    elif step["state"] in FINISHED:
        state = step["state"]
    elif step["failures"]:
        state = f"failed: {step['reason']}" if step["reason"] else "failed"
    elif waits:
        state = f"after step {' and '.join(waits)}"
    else:
        state = "you decide when it is done" if step["check"] == OWNER else "next, she checks it herself"
    return f"{step['id']}. {step['text']} - {state}"


def _dig(result, path: str):
    if not path:
        return result
    value = json.loads(result) if isinstance(result, str) else result
    for key in path.split("."):
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def judge(check: dict, result) -> tuple:
    """(passed, why not). The result itself is never kept."""
    if isinstance(result, str) and result.startswith(("Error", "Refused")):
        return False, f"{check['tool']} reported an error"
    where = check["path"] or "result"
    try:
        value, want, target = _dig(result, check["path"]), check["want"], check["value"]
        text = value if isinstance(value, str) else json.dumps(value)
        if want in ("below", "above"):
            passed = float(value) < target if want == "below" else float(value) > target
        elif want == "equals":
            passed = value == target or text == str(target)
        else:
            passed = (str(target).casefold() in text.casefold()) == (want == "contains")
    except (KeyError, IndexError, TypeError, ValueError):
        return False, f"{check['tool']} gave no {where}"
    return passed, "" if passed else f"{check['tool']}: {where} did not meet \"{want} {target}\""


async def run_check(character_id: str, check: dict, local_model: bool):
    """(passed, why not), or None when the check could not be asked at all. It sees what the round's
    model may see: otherwise a cloud model could ask whether something kept here matches."""
    try:
        check = _checked_check(check)  # no approval gate follows, and the goals file may have been changed
    except ValueError:
        return False, "its check is not a plain read-only one"
    from modules.tools.tool_orchestrator import reads_local_data  # it imports this module's callers
    # Passed or failed already tells a cloud model something about what stays here.
    if not local_model and reads_local_data(check["tool"], check["args"]):
        return None
    try:
        with character_scope(character_id, None), local_mark.scope(local_model):
            result = await executor.execute(check["tool"], **check["args"])
    except ToolTimeout:
        return False, f"{check['tool']} did not answer in time"
    if isinstance(result, str) and result.startswith(operator_stop.PREFIX):
        return None
    return judge(check, result)
