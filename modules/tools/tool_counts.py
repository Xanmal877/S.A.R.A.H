"""Runs and errors per day of each tool that needs no approval (#152), and how long any tool took
(#160): counts in a few steps of time. Numbers only, never text or arguments.

Counted in memory and added to the file from a timer at most once a minute, and at exit."""
import atexit
from bisect import bisect_left
from datetime import date, timedelta
import json
import logging
import threading

from modules import operator_stop
from modules.memory.json_file_store import locked_json, state_root, write_json_atomic
from modules.soul.action_proposals.action_proposals import RISK_APPROVAL_REQUIRED, get_risk_category
from modules.tools.tool_registry import registry

logger = logging.getLogger("ToolCounts")

FILE = "tool_counts.json"
VERSION = 1
KEEP_DAYS = 90
WRITE_EVERY_S = 60.0
ENOUGH = 5
_ERRORS = ("Error", "Refused", operator_stop.PREFIX)
_UNCOUNTED = ("tool_dispatch_check",)  # the health probe, not work of hers
STEPS_S = (1, 2, 5, 10, 30, 60, 120, 300, 600)  # upper bounds; one more step for longer
TIMED_ENOUGH = 3

_pending: dict = {}  # {state root: {day: {tool: [runs, errors]}}}
_times: dict = {}  # {state root: {day: {tool: [runs in each step]}}}
_lock = threading.Lock()
_timer = None


def counted(tool: str) -> bool:
    return (tool not in _UNCOUNTED and registry.get_tool(tool) is not None
            and get_risk_category(tool) != RISK_APPROVAL_REQUIRED)


def note(tool: str, result=None, *, raised: bool = False) -> None:
    """One run by the executor's own verdict. Never raises and never touches the disk."""
    try:
        if not counted(tool):
            return
        failed = raised or (isinstance(result, str) and result.startswith(_ERRORS))
        with _lock:
            days = _pending.setdefault(state_root(), {})
            _add(days, date.today().isoformat(), tool, 1, int(failed))
            _schedule()
    except Exception as e:  # noqa: BLE001 - counting must not change what a tool did
        logger.warning("A tool run was not counted: %s", type(e).__name__)


def took(tool: str, seconds: float) -> None:
    """How long one run took. Like note(), it never raises and never touches the disk."""
    try:
        if tool in _UNCOUNTED or registry.get_tool(tool) is None:
            return
        row = [0] * (len(STEPS_S) + 1)
        row[bisect_left(STEPS_S, seconds)] = 1
        with _lock:
            _add_times(_times.setdefault(state_root(), {}), date.today().isoformat(), tool, row)
            _schedule()
    except Exception as e:  # noqa: BLE001 - timing must not change what a tool did
        logger.warning("A tool run was not timed: %s", type(e).__name__)


def _add_times(days: dict, day: str, tool: str, row: list) -> None:
    before = days.setdefault(day, {}).get(tool, [0] * len(row))
    days[day][tool] = [a + b for a, b in zip(before, row)]


def _add(days: dict, day: str, tool: str, runs: int, errors: int) -> None:
    pair = days.setdefault(day, {}).setdefault(tool, [0, 0])
    pair[0] += runs
    pair[1] += errors


def _schedule() -> None:
    global _timer
    if _timer is None:
        _timer = threading.Timer(WRITE_EVERY_S, flush)
        _timer.daemon = True
        _timer.start()


def flush() -> None:
    """Add what is pending to each state root's file. What cannot be written is dropped."""
    global _timer
    with _lock:
        waiting, timed = dict(_pending), dict(_times)
        _pending.clear()
        _times.clear()
        if _timer is not None:
            _timer.cancel()
            _timer = None
    for root in waiting.keys() | timed.keys():
        try:
            _write(root, waiting.get(root, {}), timed.get(root, {}))
        except Exception as e:  # noqa: BLE001 - a count file never stops anything
            logger.warning("Tool counts not saved: %s", type(e).__name__)


def _write(root, new: dict, timed: dict) -> None:
    if not root.is_dir():  # nothing is created for a state that is gone
        return
    with locked_json(root / FILE) as path:
        days, times = load(path), load_times(path)
        for day, rows in new.items():
            for tool, (runs, errors) in rows.items():
                _add(days, day, tool, runs, errors)
        for day, rows in timed.items():
            for tool, row in rows.items():
                _add_times(times, day, tool, row)
        data = {"version": VERSION, "days": _recent(days)}
        if times := _recent(times):
            data["times"] = times
        write_json_atomic(path, data, compact=True)


def _recent(days: dict) -> dict:
    oldest = (date.today() - timedelta(days=KEEP_DAYS - 1)).isoformat()
    return {day: rows for day, rows in sorted(days.items()) if day >= oldest}


def load(path) -> dict:
    """The saved days, {} when there is no file. A broken or newer one raises and stays as it is."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if data["version"] != VERSION or not all(_whole(rows) for rows in data["days"].values()):
        raise ValueError("unknown tool counts")
    return data["days"]


def load_times(path) -> dict:
    """The saved time steps, {} when there is none or a row does not fit."""
    try:
        times = json.loads(path.read_text(encoding="utf-8")).get("times", {})
        return {day: {tool: row for tool, row in rows.items()
                      if len(row) == len(STEPS_S) + 1 and all(type(n) is int for n in row)}
                for day, rows in times.items()}
    except FileNotFoundError:
        return {}


def usual(tool: str):
    """The step, in seconds, that half of the kept runs stayed within; None when too few."""
    root = state_root()
    try:
        days = load_times(root / FILE)
    except Exception as e:  # noqa: BLE001 - a broken file means nothing is known
        logger.warning("Tool times not read: %s", type(e).__name__)
        days = {}
    with _lock:
        for day, rows in _times.get(root, {}).items():
            for name, row in rows.items():
                _add_times(days, day, name, row)
    found = [rows[tool] for rows in _recent(days).values() if tool in rows]
    total = [sum(step) for step in zip(*found)]
    if sum(total) < TIMED_ENOUGH:
        return None
    reached = 0
    for bound, count in zip((*STEPS_S, STEPS_S[-1] * 2), total):
        reached += count
        if reached * 2 >= sum(total):
            return bound


def usual_words(seconds) -> str:
    if seconds > STEPS_S[-1]:
        return f"usually over {STEPS_S[-1] // 60} min"
    return f"usually {seconds} s" if seconds < 60 else f"usually {seconds // 60} min"


def _whole(rows) -> bool:
    return all(isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair)
               for pair in rows.values())


def totals() -> dict:
    """{tool: (runs, errors, first day)} over the kept days, what is not yet written included."""
    root = state_root()
    try:
        days = load(root / FILE)
    except Exception as e:  # noqa: BLE001 - a broken file means nothing is known
        logger.warning("Tool counts not read: %s", type(e).__name__)
        days = {}
    with _lock:
        for day, rows in _pending.get(root, {}).items():
            for tool, (runs, errors) in rows.items():
                _add(days, day, tool, runs, errors)
    oldest = (date.today() - timedelta(days=KEEP_DAYS - 1)).isoformat()
    found = {}
    for day in sorted(day for day in days if day >= oldest):
        for tool, (runs, errors) in days[day].items():
            before = found.get(tool, (0, 0, day))
            found[tool] = (before[0] + runs, before[1] + errors, before[2])
    return found


def summary(total) -> str:
    """Plain words for one row of totals(), or None for a tool never counted."""
    if total is None:
        return "too few to tell (no runs counted yet)"
    runs, errors, since = total
    if runs < ENOUGH:
        return f"too few to tell ({runs} run{'s' if runs > 1 else ''} since {since})"
    return f"worked {runs - errors} of {runs} times since {since}"


atexit.register(flush)
