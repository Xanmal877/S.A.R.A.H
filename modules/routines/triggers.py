"""When a routine is due. A clock change runs a time once: the first of a repeated hour, and a
skipped time the length of the gap later."""
import os
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from modules.quiet_hours import parse_days
from modules.soul.goals import own_goals

MIN_EVERY_MIN = 15
MAX_EVERY_MIN = 7 * 24 * 60
LOOK_BACK_DAYS = 400
EVENTS = tuple(own_goals.STARTING)
_CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def own_zone() -> str:
    """His IANA zone; "" (the system's local time) when it has no name."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name:
        name = os.path.realpath("/etc/localtime").partition("/zoneinfo/")[2]
    try:
        ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return ""
    return name


def checked_zone(name: str) -> str:
    if name:
        try:
            ZoneInfo(name)
        except (KeyError, ValueError, OSError):
            raise ValueError(f"there is no time zone {name!r}; names look like Europe/Berlin") from None
    return name


def instant(day: date, clock: str, zone: str) -> float:
    return datetime.combine(day, time.fromisoformat(clock),
                            tzinfo=ZoneInfo(zone) if zone else None).timestamp()


def local(at: float, zone: str) -> datetime:
    return datetime.fromtimestamp(at, ZoneInfo(zone) if zone else None)


def _clock(text) -> str:
    padded = str(text).zfill(5)
    if not _CLOCK.fullmatch(padded):
        raise ValueError(f"times are HH:MM from 00:00 to 23:59, not {text!r}")
    return padded


def daily(clock: str, days: str = "daily") -> dict:
    return {"kind": "daily", "at": _clock(clock), "days": parse_days(days)}


def every(minutes: int) -> dict:
    if type(minutes) is not int or not MIN_EVERY_MIN <= minutes <= MAX_EVERY_MIN:
        raise ValueError(f"an interval is {MIN_EVERY_MIN} to {MAX_EVERY_MIN} minutes")
    return {"kind": "every", "minutes": minutes}


def once(text: str) -> dict:
    day, _, clock = text.replace(" ", "T").partition("T")
    return {"kind": "once", "date": date.fromisoformat(day).isoformat(), "at": _clock(clock)}


def event(kind: str) -> dict:
    if kind not in EVENTS:
        raise ValueError(f"the runtime's events are {', '.join(EVENTS)}")
    return {"kind": "event", "event": kind}


def _daily_between(trigger, zone, since, now) -> list:
    day = max(local(since, zone).date() - timedelta(days=1),
              local(now, zone).date() - timedelta(days=LOOK_BACK_DAYS))
    found, last = [], local(now, zone).date() + timedelta(days=1)
    while day <= last:
        if day.weekday() in trigger["days"]:
            at = instant(day, trigger["at"], zone)
            if since < at <= now:
                found.append(at)
        day += timedelta(days=1)
    return found


def due_between(trigger: dict, zone: str, since: float, now: float) -> tuple:
    """(the latest time due in (since, now], how many were due); (None, 0) for none and for events."""
    kind = trigger["kind"]
    if kind == "every":
        step = trigger["minutes"] * 60
        count = int((now - since) // step)
        return (since + count * step, count) if count > 0 else (None, 0)
    if kind == "once":
        at = instant(date.fromisoformat(trigger["date"]), trigger["at"], zone)
        return (at, 1) if since < at <= now else (None, 0)
    found = _daily_between(trigger, zone, since, now) if kind == "daily" else []
    return (found[-1], len(found)) if found else (None, 0)


def next_due(trigger: dict, zone: str, since: float):
    """The first time due after `since`, or None."""
    kind = trigger["kind"]
    if kind == "every":
        return since + trigger["minutes"] * 60
    if kind == "once":
        return due_between(trigger, zone, since, float(2 ** 40))[0]
    day = local(since, zone).date()
    for ahead in range(-1, 9):
        at = instant(day + timedelta(days=ahead), trigger["at"], zone)
        if at > since and (day + timedelta(days=ahead)).weekday() in trigger["days"]:
            return at
    return None


def describe(trigger: dict) -> str:
    kind = trigger["kind"]
    if kind == "every":
        return f"every {trigger['minutes']} minutes"
    if kind == "once":
        return f"once on {trigger['date']} at {trigger['at']}"
    if kind == "event":
        return f"when the runtime sees {trigger['event']}"
    days = "daily" if len(trigger["days"]) == 7 else ",".join(
        ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[day] for day in trigger["days"])
    return f"{days} at {trigger['at']}"
