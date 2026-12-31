"""Operator-set quiet hours and focus modes (#97, #155). Only `sarah_ctl.py quiet`, `focus`
and the panel's buttons write them; nothing is guessed from activity, windows, screen or sound.
A file that is there but cannot be read counts as quiet."""
import json
import logging
import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modules import audit_log
from modules.memory.json_file_store import locked_json, state_root, write_json_atomic

logger = logging.getLogger("QuietHours")

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MODES = json.loads(Path(__file__).with_name("focus_modes.json").read_text(encoding="utf-8"))
MAX_FOCUS_HOURS = MODES["focus"]["max_hours"]
MAX_PERIODS = 50
UNREADABLE = "the quiet hours file is unreadable"
_CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_reported = set()


def _path():
    return state_root() / "quiet_hours.json"


def _empty():
    return {"version": 1, "periods": [], "focus_until": None}


def _period_ok(period):
    return (isinstance(period, dict) and isinstance(period.get("days"), list) and period["days"]
            and all(type(day) is int and 0 <= day < 7 for day in period["days"])
            and all(isinstance(period.get(key), str) and _CLOCK.fullmatch(period[key])
                    for key in ("from", "to"))
            and period["from"] != period["to"])


def load() -> dict:
    """The saved settings; ValueError or OSError when they cannot be trusted."""
    path = _path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if os.path.lexists(path):
            raise
        return _empty()
    except RecursionError:
        raise ValueError("too deeply nested") from None
    if not (isinstance(data, dict) and data.get("version") == 1
            and isinstance(data.get("periods"), list) and all(map(_period_ok, data["periods"]))):
        raise ValueError("unsupported or malformed quiet hours file")
    until = data.get("focus_until")
    if until is not None and (not isinstance(until, str) or datetime.fromisoformat(until).tzinfo is None):
        raise ValueError("malformed focus end time")
    if data.get("focus_mode", "focus") not in tuple(MODES):
        raise ValueError("unknown focus mode")
    return data


def _covers(period, local) -> bool:
    clock, day = f"{local:%H:%M}", local.weekday()
    start, end, days = period["from"], period["to"], period["days"]
    if start < end:
        return day in days and start <= clock < end
    return (day in days and clock >= start) or ((day - 1) % 7 in days and clock < end)


def describe(period) -> str:
    days = ",".join(DAYS[day] for day in period["days"])
    return f"{days} {period['from']}-{period['to']}"


def quiet(now: datetime = None) -> str | None:
    """Why it is quiet at `now`, or None."""
    try:
        data = load()
    except (OSError, ValueError, RuntimeError) as e:
        if str(e) not in _reported:
            _reported.add(str(e))
            logger.warning("%s, so it counts as quiet: %s", UNREADABLE.capitalize(), e)
        return UNREADABLE
    now = (now or datetime.now(timezone.utc)).astimezone()
    if name := _running(data, now):
        end = datetime.fromisoformat(data["focus_until"]).astimezone()
        return f"{MODES[name]['label']} until {end:%H:%M}"
    period = next((p for p in data["periods"] if _covers(p, now)), None)
    return f"quiet hours {describe(period)}" if period else None


def _running(data, now) -> str | None:
    until = data.get("focus_until")
    return data.get("focus_mode", "focus") if until and now < datetime.fromisoformat(until) else None


def mode(now: datetime = None) -> str | None:
    """The focus mode he switched on that is still running, or None."""
    try:
        return _running(load(), (now or datetime.now(timezone.utc)).astimezone())
    except (OSError, ValueError, RuntimeError):
        return None


def passes(urgency) -> bool:
    """Whether a notice the runtime raises itself gets through the quiet."""
    return urgency in MODES[mode() or "focus"]["passes"]


def may_speak(answering: bool) -> bool:
    name = mode()
    if name and MODES[name]["speaks"] == "never":
        return False
    return answering or not quiet()


def sound_allowed() -> bool:
    name = mode()
    return not name or MODES[name]["sound"]


def frees_computer() -> bool:
    """He wants the computer for something else: heavy housekeeping waits."""
    name = mode()
    return bool(name) and MODES[name]["frees_computer"]


@contextmanager
def _edit():
    with locked_json(_path()):
        data = load()
        yield data
        write_json_atomic(_path(), data)
    audit_log.note("setting.changed", "quiet hours", actor="operator")


def parse_days(text: str) -> list:
    """'mon-fri', 'sat,sun', 'fri-mon' or 'daily'."""
    if text.lower() == "daily":
        return list(range(7))
    days = set()
    for part in text.lower().split(","):
        first, dash, last = part.partition("-")
        if first not in DAYS or (dash and last not in DAYS):
            raise ValueError(f"days look like mon-fri, sat,sun or daily, not {text!r}")
        start, end = DAYS.index(first), DAYS.index(last if dash else first)
        days.update((start + step) % 7 for step in range((end - start) % 7 + 1))
    return sorted(days)


def _clock(text: str) -> str:
    padded = text.zfill(5)
    if not _CLOCK.fullmatch(padded):
        raise ValueError(f"times are HH:MM from 00:00 to 23:59, not {text!r}")
    return padded


def add(days: str, start: str, end: str) -> dict:
    period = {"days": parse_days(days), "from": _clock(start), "to": _clock(end)}
    if period["from"] == period["to"]:
        raise ValueError("a quiet period cannot start and end at the same time")
    with _edit() as data:
        if len(data["periods"]) >= MAX_PERIODS:
            raise ValueError(f"there are already {MAX_PERIODS} quiet periods")
        data["periods"].append(period)
    return period


def remove(number: int) -> dict:
    """Removes the period `quiet list` shows as `number`."""
    with _edit() as data:
        if not 1 <= number <= len(data["periods"]):
            raise ValueError(f"there is no quiet period {number}")
        return data["periods"].pop(number - 1)


def clear() -> None:
    """Removes every period; an unreadable file is deleted, which is the way out of it."""
    try:
        with _edit() as data:
            data["periods"] = []
    except ValueError:
        _path().unlink(missing_ok=True)
        audit_log.note("setting.changed", "quiet hours", "cleared", "operator")


def focus_on(hours: int = 1, now: datetime = None, mode: str = "focus") -> datetime:
    if mode not in MODES:
        raise ValueError(f"the focus modes are {', '.join(MODES)}")
    longest = MODES[mode]["max_hours"]
    if not isinstance(hours, int) or not 1 <= hours <= longest:
        raise ValueError(f"{MODES[mode]['label']} lasts 1 to {longest} hours")
    # Counted in UTC, so a clock change does not stretch or cut it.
    until = (now or datetime.now(timezone.utc)).astimezone(timezone.utc) + timedelta(hours=hours)
    with _edit() as data:
        data["focus_until"] = until.isoformat(timespec="seconds")
        data.pop("focus_mode", None)
        if mode != "focus":
            data["focus_mode"] = mode
    return until.astimezone()


def focus_off() -> bool:
    """False when focus was not on."""
    with _edit() as data:
        was, data["focus_until"] = data.get("focus_until"), None
        data.pop("focus_mode", None)
    return bool(was) and datetime.now(timezone.utc) < datetime.fromisoformat(was)
