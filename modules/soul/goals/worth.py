"""What an answer is worth (#141): how unsure she is, times what depends on it, times how often its
tool answered before, per round it costs. A fixed rule over stored goals and his list; no model."""

from datetime import datetime, timedelta
import re

from modules.inbox import store as inbox
from modules.soul.goals.goals import UNATTENDED

MIN_WORTH = 0.05
FRESH_DAYS = 7
LEAST_UNSURE = 0.1
LOOK_BACK = timedelta(days=30)
# The words that name what each errand is about; an event names its own subject.
WORDS = {"failed-services": ("service", "services"), "machine-health": ("machine", "disk", "memory"),
         "recent-changes": ("changes", "update"), "containers": ("container", "containers"),
         "remember": ("remember",), "who-i-am": ("interests",), "what-plays": ("music", "playing"),
         "quiet-check": ("machine",)}


def estimate(goals: dict, items: list, template: dict, cause: dict, now: datetime) -> dict:
    """The numbers and `value` for asking this once more."""
    mine = [g for g in goals.values() if g.get("origin") == "self"]
    since = (now - LOOK_BACK).isoformat()
    asked = [g for g in mine if g["created_at"] > since and (g.get("question") or {}).get("used")
             and _tools_of(g) == template["tools"]]
    answered = sum(g["status"] == "completed" for g in asked)
    rounds = [(g.get("checkpoint") or {}).get("rounds") or 1 for g in asked]
    numbers = {"unsure": _unsure(mine, template["id"], cause, now),
               "depends": _depending(goals, items, _words(template, cause)),
               "answered": answered, "asked": len(asked),
               "cost": sum(rounds) / len(rounds) if rounds else 1.0}
    rate = (answered + 1) / (len(asked) + 2)
    value = numbers["unsure"] * (1 + numbers["depends"]) * rate / numbers["cost"]
    return {**numbers, "value": round(value, 4)}


def _tools_of(goal: dict) -> tuple:
    from modules.soul.goals import own_goals  # it imports this module
    return own_goals.satisfying_tools(goal)


def _unsure(mine: list, template_id: str, cause: dict, now: datetime) -> float:
    """1 when the last look at it brought no answer; else it grows with the answer's age."""
    same = [g for g in mine if g.get("template") == template_id
            and (cause["kind"] == "drive" or g.get("cause") == cause)
            and (g.get("question") or {}).get("used")]
    last = max(same, key=lambda g: g["created_at"], default=None)
    if last is None or last["status"] != "completed":
        return 1.0
    age = (now - datetime.fromisoformat(last["created_at"])) / timedelta(days=FRESH_DAYS)
    return round(min(1.0, max(LEAST_UNSURE, age)), 4)


def _words(template: dict, cause: dict) -> tuple:
    if cause["kind"] == "drive":
        return WORDS.get(template["id"], ())
    return (cause["subject"].split()[-1].removesuffix(".service"),)


def _depending(goals: dict, items: list, words: tuple) -> int:
    """His open goals and items that name the subject."""
    if not words:
        return 0
    named = re.compile(rf"\b({'|'.join(map(re.escape, words))})\b", re.IGNORECASE)
    texts = [f"{g['title']} {g.get('next_action', '')}" for g in goals.values()
             if g.get("origin") != "self" and g.get("person_id") in UNATTENDED
             and g["status"] not in ("completed", "abandoned")]
    texts += [f"{i['text']} {i['project']} {i['next_step']}" for i in items if i["state"] == "open"]
    return sum(named.search(text) is not None for text in texts)


def his_items(character_id: str) -> list:
    try:
        return inbox.read(character_id)["people"].get(inbox.OPERATOR, {}).get("items", [])
    except (OSError, ValueError):
        return []


def sentence(numbers: dict) -> str:
    try:
        return (f"worth asking {numbers['value']:.2f}: unsure {numbers['unsure']:.2f}, "
                f"{numbers['depends']} of his goals and items depend on it, and its tool answered "
                f"{numbers['answered']} of {numbers['asked']} times before at {numbers['cost']:.1f} round(s) each.")
    except (KeyError, TypeError, ValueError):
        return "worth asking: not readable"
