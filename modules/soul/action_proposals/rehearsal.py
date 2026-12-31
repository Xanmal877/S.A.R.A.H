"""What an action that needs approval would meet: read, never run, and no model (#144)."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from modules import operator_stop
from modules.memory import local_mark
from modules.soul.action_proposals import alternatives
from modules.soul.experience import lessons, postconditions
from modules.tools import skill_catalogue

FIELD = "rehearsal"
LOOK_SECONDS = 2.0
STALE = timedelta(minutes=10)
ENOUGH = 5
MARGIN = 0.3
NAMED_AGAIN = timedelta(days=7)
UNTRIABLE = "its effect cannot be checked beforehand"
_now = datetime.now
# tool -> (how a target reads when it is there or running, when it is not)
WORDS = {tool: ("installed", "not installed") if tool.endswith("_package") else ("running", "not running")
         for tool in postconditions.TABLE}
# A restart does something to a running target, so running is never "already done".
_AGAIN = ("restart_service", "restart_container")


def look(tool, args) -> dict:
    """The record stored with a proposal. It holds no text from the arguments."""
    states, compared = [], []
    if postconditions.names_of(tool, args) and not operator_stop.is_stopped():
        with ThreadPoolExecutor(1) as apart:  # the caller may be inside an event loop
            states = apart.submit(asyncio.run, postconditions.look(tool, args, LOOK_SECONDS)).result()
            compared = apart.submit(asyncio.run, alternatives.compare(tool, args, states)).result()
    return {"at": _now().isoformat(timespec="seconds"), "states": states,
            "missing": skill_catalogue.missing(skill_catalogue.needs(tool)),
            **({"compared": compared} if compared else {})}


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


def _subject(tool, args) -> str:
    return lessons.subject_of(tool, args).removesuffix(".service")


def _record(rows, tool, subject) -> tuple:
    """(worked, checked) of this tool on this target."""
    verdicts = [result["verdict"] for row in rows
                if row["tool"] == tool and row["subject"].removesuffix(".service") == subject
                for result in row["results"] if result["verdict"] != lessons.UNCHECKED]
    return verdicts.count(postconditions.CONFIRMED), len(verdicts)


def _named_lately(proposals, other, subject) -> bool:
    since = (_now() - NAMED_AGAIN).isoformat()
    return any(isinstance(row.get(FIELD), dict) and row[FIELD].get("rather") == other and row["created_at"] > since
               and _subject(row["tool"], row["args"]) == subject for row in proposals)


def rather(store, tool, args):
    """(other tool, its record, this one's) when another way to the same end has clearly done better."""
    mine, subject = postconditions.TABLE.get(tool), _subject(tool, args)
    if not mine or not subject:
        return None
    rows = local_mark.visible(lessons.peek(store.character_id)["subjects"])
    worked, checked = own = _record(rows, tool, subject)
    if checked < ENOUGH:
        return None
    better = []
    for other, row in postconditions.TABLE.items():
        theirs = _record(rows, other, subject)
        if (other != tool and (row.argv, row.expected) == (mine.argv, mine.expected) and theirs[1] >= ENOUGH
                and theirs[0] / theirs[1] - worked / checked >= MARGIN - 1e-9
                and not skill_catalogue.missing(skill_catalogue.needs(other))):
            better.append((theirs[0] / theirs[1], other, theirs))
    if not better:
        return None
    _, other, theirs = max(better)
    return None if _named_lately(store.peek(), other, subject) else (other, theirs, own)


def rather_line(tool, args, found) -> str:
    other, (worked, checked), own = found
    return (f" What you would rather do: {other}, which has worked {worked} of {checked} times on "
            f"{_subject(tool, args)} ({tool}: {own[0]} of {own[1]}). Say so once; this is filed as asked.")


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
    old = _now() - at.replace(tzinfo=None) > STALE
    return f" (looked {at:%Y-%m-%d %H:%M}, may be out of date)" if old else ""


def stale(found) -> bool:
    return not isinstance(found, dict) or bool(_age(found))


def line(entry, found=None) -> str:
    """One plain line; empty for a proposal that was never rehearsed."""
    found = found or entry.get(FIELD)
    if not isinstance(found, dict) or not all(isinstance(found.get(key) or [], list) for key in ("states", "missing")):
        return ""
    tool = entry.get("tool")
    parts = _target(tool, entry.get("args"), found) + _history(entry.get("expectation"))
    parts += [f"needs {what}, which is not here" for what in found.get("missing") or []]
    return "; ".join(parts) + _age(found)
