"""What an action that needs approval would meet: read, never run, and no model (#144)."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from modules import operator_stop
from modules.soul.experience import lessons, postconditions
from modules.tools import skill_catalogue

FIELD = "rehearsal"
LOOK_SECONDS = 2.0
STALE = timedelta(minutes=10)
UNTRIABLE = "cannot be tried out beforehand"
_now = datetime.now
# tool -> (how a target reads when it is there or running, when it is not)
WORDS = {tool: ("installed", "not installed") if tool.endswith("_package") else ("running", "not running")
         for tool in postconditions.TABLE}
# A restart does something to a running target, so running is never "already done".
_AGAIN = ("restart_service", "restart_container")


def look(tool, args) -> dict:
    """The record stored with a proposal. It holds no text from the arguments."""
    states = []
    if postconditions.names_of(tool, args) and not operator_stop.is_stopped():
        with ThreadPoolExecutor(1) as apart:  # the caller may be inside an event loop
            states = apart.submit(asyncio.run, postconditions.look(tool, args, LOOK_SECONDS)).result()
    return {"at": _now().isoformat(timespec="seconds"), "states": states,
            "missing": skill_catalogue.missing(skill_catalogue.needs(tool))}


def already(tool, found) -> bool:
    states, row = found.get("states"), postconditions.TABLE.get(tool)
    return bool(states) and tool not in _AGAIN and all(state is row.expected for state in states)


def pointless(tool, found) -> str:
    """Why filing it achieves nothing as things are; empty when it may achieve something."""
    if not found:
        return ""
    why = ["it is already as wanted"] if already(tool, found) else []
    why += [f"it needs {what}, which is not here" for what in found.get("missing") or []]
    return " and ".join(why)


def _target(tool, args, found) -> list:
    names = [lessons._name(name) for name in postconditions.names_of(tool, args)]
    states, words = found.get("states") or [], WORDS.get(tool)
    if not words or not names or len(states) != len(names):
        return [UNTRIABLE]
    seen = ", ".join(
        f"cannot tell what {name} is like" if state is None else f"{name} is {words[0 if state else 1]}"
        for name, state in zip(names, states))
    if already(tool, found):
        return [f"{seen} now, which is already as wanted"]
    wanted = words[0 if postconditions.TABLE[tool].expected else 1]
    again = " again" if tool in _AGAIN and all(states) else ""
    subject = "it" if len(names) == 1 else "they"
    return [f"{seen} now", f"afterwards {subject} should be {wanted}{again}"]


def _history(expected) -> list:
    if not isinstance(expected, dict) or expected.get("scope") != "subject":
        return []
    return [f"worked {expected.get('worked')} of {expected.get('checked')} times"]


def _age(found) -> str:
    try:
        at = datetime.fromisoformat(found["at"])
    except (KeyError, TypeError, ValueError):
        return ""
    return f" (looked {at:%Y-%m-%d %H:%M}, may be out of date)" if _now() - at > STALE else ""


def stale(found) -> bool:
    return not isinstance(found, dict) or bool(_age(found))


def line(entry, found=None) -> str:
    """One plain line; empty for a proposal that was never rehearsed."""
    found = found or entry.get(FIELD)
    if not isinstance(found, dict):
        return ""
    tool = entry.get("tool")
    parts = _target(tool, entry.get("args"), found) + _history(entry.get("expectation"))
    parts += [f"needs {what}, which is not here" for what in found.get("missing") or []]
    return "; ".join(parts) + _age(found)
