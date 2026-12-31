"""How sure she is, from what her checked actions did (#165): decayed counts with a date, no text.

It changes which question of hers comes first and nothing else: no gate and no approval reads it."""
from datetime import datetime

HALF_LIFE_DAYS = 14
PRIOR = 2.0  # of each, so she starts in the middle
LAST = 4
LOW = 0.4


def valid(counts) -> bool:
    return (isinstance(counts, dict) and isinstance(counts.get("at"), str)
            and all(type(counts.get(key)) in (int, float) and 0 <= counts[key] < 1e9
                    for key in ("worked", "missed")))


def _aged(counts, now: datetime) -> tuple:
    """(worked, missed) as they weigh now."""
    if not valid(counts):
        return 0.0, 0.0
    try:
        days = (now.astimezone() - datetime.fromisoformat(counts["at"]).astimezone()).total_seconds() / 86400
    except (ValueError, OverflowError, OSError):
        return 0.0, 0.0
    left = 0.5 ** (max(0.0, days) / HALF_LIFE_DAYS)
    return counts["worked"] * left, counts["missed"] * left


def counted(counts, worked: bool, now: datetime = None) -> dict:
    now = (now or datetime.now()).astimezone()
    good, bad = _aged(counts, now)
    return {"worked": round(good + worked, 6), "missed": round(bad + (not worked), 6),
            "at": now.isoformat(timespec="seconds")}


def value(counts, now: datetime = None) -> float:
    good, bad = _aged(counts, now or datetime.now())
    return (good + PRIOR) / (good + bad + 2 * PRIOR)


def rebuilt(results):
    """The counts of (at, worked) pairs, for a file that kept none; None when there are none."""
    counts = None
    for at, worked in sorted(results):
        try:
            counts = counted(counts, worked, datetime.fromisoformat(at))
        except (ValueError, OverflowError, OSError):
            continue
    return counts
