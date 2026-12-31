"""What happened between her and one person, written by the runtime and never by a model.

Events are a kind and a day, never what was said. Familiarity only changes her tone:
nothing that permits, approves, reveals or orders may read it."""
import logging
from datetime import date, datetime

from modules.soul.person_profiles import get_person_profile_store

logger = logging.getLogger("Relationship")

KINDS = {
    "first_talk": "first talk",
    "talk_after_pause": "talk after a long pause",
    "correction": "correction from them",
    "proposal_approved": "proposal approved",
    "proposal_rejected": "proposal rejected",
    "goal_together": "goal finished together",
    "promise_kept": "their goal done",
    "promise_broken": "their goal dropped",
}
MAX_EVENTS = 200
LONG_PAUSE_DAYS = 14
STEP = 1 / 30           # gained by one day with contact
GRACE_DAYS = 7          # nothing fades before this
HALF_LIFE_DAYS = 180
WORDS = ((0.2, "you hardly know each other yet"), (0.5, "you know each other a little"),
         (0.8, "you know each other well"), (1.01, "you know each other very well"))


def _sound_contact(contact) -> bool:
    if not contact:
        return isinstance(contact, dict)
    try:
        date.fromisoformat(contact["day"])
        return type(contact["familiarity"]) in (int, float) and type(contact.get("days", 0)) is int
    except (KeyError, TypeError, ValueError):
        return False


def _sound(history) -> bool:
    return (isinstance(history, dict) and isinstance(history.get("events"), list)
            and all(isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("kind", "day", "at"))
                    for row in history["events"])
            and isinstance(history.get("older"), dict)
            and all(type(count) is int for count in history["older"].values())
            and _sound_contact(history.get("contact")))


def _read(profile) -> dict:
    """The history, or {} when there is none or it is damaged."""
    history = (profile or {}).get("relationship")
    return history if _sound(history) else {}


def _history(profile: dict) -> dict:
    """For writing: a damaged history starts again."""
    if not _sound(profile.get("relationship")):
        profile["relationship"] = {"events": [], "older": {}, "contact": {}}
    return profile["relationship"]


def _days_since(day: str, today: date) -> int:
    return max(0, (today - date.fromisoformat(day)).days)


def familiarity(profile: dict, today: date = None) -> float:
    contact = _read(profile).get("contact")
    if not contact:
        return 0.0
    gone = _days_since(contact["day"], today or date.today()) - GRACE_DAYS
    return contact["familiarity"] * 0.5 ** (max(0, gone) / HALF_LIFE_DAYS)


def _add(history: dict, kind: str, now: datetime) -> None:
    day = now.date().isoformat()
    events = history["events"]
    if any(row["kind"] == kind and row["day"] == day for row in events):
        return
    events.append({"kind": kind, "day": day, "at": now.isoformat(timespec="seconds")})
    while len(events) > MAX_EVENTS:
        oldest = events.pop(0)["kind"]
        history["older"][oldest] = history["older"].get(oldest, 0) + 1


def _contact(history: dict, profile: dict, now: datetime) -> None:
    today, contact = now.date(), history["contact"]
    if contact.get("day") == today.isoformat():
        return
    level = min(1.0, familiarity(profile, today) + STEP)
    history["contact"] = {"days": contact.get("days", 0) + 1, "day": today.isoformat(),
                          "familiarity": level}


def talked(character_id: str, person_id: str, corrected: bool, now: datetime = None) -> None:
    """One answered message from a person the application bound."""
    now = now or datetime.now()
    with get_person_profile_store(character_id)._edit(person_id) as profile:
        history = _history(profile)
        last = history["contact"].get("day")
        if last is None:
            _add(history, "first_talk", now)
        elif _days_since(last, now.date()) >= LONG_PAUSE_DAYS:
            _add(history, "talk_after_pause", now)
        if corrected:
            _add(history, "correction", now)
        _contact(history, profile, now)


def record(character_id: str, person_id: str, *kinds: str, create: bool = False,
           now: datetime = None) -> None:
    """Without `create`, only a person who already has a profile gets an event, so a
    made-up id never appears. A failure here never stops what really happened."""
    if not person_id or not kinds:
        return
    try:
        store = get_person_profile_store(character_id)
        if not create and store.get_profile(person_id) is None:
            return
        with store._edit(person_id) as profile:
            for kind in kinds:
                _add(_history(profile), kind, now or datetime.now())
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        logger.warning("Could not record a relationship event: %s", type(e).__name__)


def _last_talked(contact: dict, today: date) -> str:
    days = _days_since(contact["day"], today)
    return "today" if not days else "yesterday" if days == 1 else f"{days} days ago"


def tone_line(profile: dict, today: date = None) -> str:
    contact = _read(profile).get("contact")
    if not contact:
        return ""
    today = today or date.today()
    level = familiarity(profile, today)
    words = next(text for limit, text in WORDS if level < limit)
    return f"For your tone only: {words}; you last talked {_last_talked(contact, today)}."


def described(profile: dict, today: date = None) -> list:
    """Lines for the operator."""
    history = _read(profile)
    if not history:
        return []
    contact = history["contact"]
    lines = [f"familiarity {familiarity(profile, today):.2f}  ({contact.get('days', 0)} day(s) with "
             f"contact, last {contact.get('day', 'never')})"]
    lines += [f"event {row['at'][:19]}  {KINDS.get(row['kind'], row['kind'])}" for row in history["events"]]
    if history["older"]:
        lines.append("older events: " + ", ".join(
            f"{count} {KINDS.get(kind, kind)}" for kind, count in sorted(history["older"].items())))
    return lines
