"""What an answer is worth (#159): the bits she expects to learn, per round it costs. No model.

Each question has a closed list of n answers. Over the answers it got before:
  w(i)    = sum, over the times it was i, of 0.5 ** (age in days / 30)
  p(i)    = (w(i) + 0.5) / (sum of w + n * 0.5)
  H       = -sum p(i) * log2 p(i), the bits one answer can tell
  chance  = (answered + 1) / (asked + 2), for its tools over the last 30 days
  changed = 1 - exp(-rate * days since the last look), with
            rate = (changes seen + 1) / (days from the first answer to the last + 7);
            1 before the first look, and for an event, which is itself a sign of change
  gain    = H * chance * changed
  worth   = gain * (1 + what depends on it) / cost in rounds
What an answer in fact gave is -log2 of what was expected of it: (1 - changed) on the last answer
plus changed * p(i).

Worked example: fine, fine and filling, all 30 days ago, of (fine, filling, nearly full); the tool
answered 3 of 3; 1 thing depends on it and it costs 2 rounds. w = 1, 0.5, 0, so p = 1/2, 1/3, 1/6
and H = 1.459; chance = 4/5; one change over 0 days gives rate 2/7 and changed = 1.000;
gain = 1.167 bits and worth = 1.167.
"""

from collections import Counter
from datetime import datetime, timedelta
import math
import re

from modules.inbox import store as inbox
from modules.soul.goals.goals import UNATTENDED

MIN_WORTH = 0.1
# While she wants to do better, questions about something that went wrong weigh more (#165).
WENT_WRONG = ("failed-services", "own-record", "service-failed", "disk-low", "backup-failed",
              "action-contradicted", "project-problem")
HIGH_COMPETENCE = 0.6
WRONG_WEIGHT = 1.5
# While she is unsure, looking again comes before what would have her file a new action.
LOOKS_AGAIN = ("action-contradicted",)
AGAIN_WEIGHT = 2.0  # enough for a two-answer question to pass a new three-answer one
PRIOR = 0.5
HALF_LIFE_DAYS = 30
CHANGE_DAYS = 7
LOOK_BACK = timedelta(days=30)
# The words that name what each errand is about; an event names its own subject.
WORDS = {"failed-services": ("service", "services"), "machine-health": ("machine", "disk", "memory"),
         "recent-changes": ("changes", "update"), "containers": ("container", "containers"),
         "remember": ("remember",), "who-i-am": ("interests",), "what-plays": ("music", "playing"),
         "quiet-check": ("machine",)}


def _days(since: str, now: datetime) -> float:
    return max(0.0, (now - datetime.fromisoformat(since)) / timedelta(days=1))


def _seen_at(goal: dict) -> str:
    return (goal.get("question") or {}).get("at") or goal["created_at"]


def looks(goals: dict, template_id: str, cause: dict) -> list:
    """Her finished looks at this one question, oldest first."""
    found = [g for g in goals.values()
             if g.get("origin") == "self" and g.get("template") == template_id and g["status"] == "completed"
             and (cause["kind"] == "drive" or g.get("cause") == cause)]
    return sorted(found, key=lambda goal: str(_seen_at(goal)))


def answered(seen: list, answers: tuple) -> list:
    """(when, answer, mark) of the looks that stored one of the answers."""
    rows = [(_seen_at(g), g.get("question") or {}) for g in seen]
    return [(at, q["answer"], q.get("mark")) for at, q in rows if q.get("answer") in answers and _dated(at)]


def _dated(at) -> bool:
    """A time that can be counted from; a damaged record is left out."""
    try:
        return datetime.fromisoformat(at).tzinfo is None
    except (TypeError, ValueError):
        return False


def probabilities(answers: tuple, past: list, now: datetime) -> dict:
    weight = dict.fromkeys(answers, PRIOR)
    for at, answer, _ in past:
        weight[answer] += 0.5 ** (_days(at, now) / HALF_LIFE_DAYS)
    total = sum(weight.values())
    return {answer: w / total for answer, w in weight.items()}


def entropy(chances: dict) -> float:
    return -sum(p * math.log2(p) for p in chances.values() if p > 0)


def changed_since(seen: list, past: list, cause: dict, now: datetime) -> float:
    if not seen or cause["kind"] != "drive":
        return 1.0
    changes = sum(before[2] != after[2] for before, after in zip(past, past[1:]))
    span = _days(past[0][0], datetime.fromisoformat(past[-1][0])) if past else 0.0
    rate = (changes + 1) / (span + CHANGE_DAYS)
    return 1 - math.exp(-rate * _days(_seen_at(seen[-1]), now))


def bits_of(goals: dict, template: dict, cause: dict, answer: str, now: datetime) -> float:
    """What this answer told her, given what she expected."""
    seen = looks(goals, template["id"], cause)
    past = answered(seen, template["answers"])
    changed = changed_since(seen, past, cause, now)
    expected = changed * probabilities(template["answers"], past, now)[answer]
    if past and past[-1][1] == answer:
        expected += 1 - changed
    return round(max(0.0, -math.log2(max(expected, 1e-6))), 4)


def mark_of_last(goals: dict, template: dict, cause: dict) -> list:
    past = answered(looks(goals, template["id"], cause), template["answers"])
    return (past[-1][2] or []) if past else []


def _record(goals: dict, template: dict, now: datetime) -> dict:
    """How often its tools answered, and at what cost in rounds."""
    since = (now - LOOK_BACK).isoformat()
    asked = [g for g in goals.values()
             if g.get("origin") == "self" and g["created_at"] > since
             and (g.get("question") or {}).get("used") and _tools_of(g) == template["tools"]]
    rounds = [(g.get("checkpoint") or {}).get("rounds") or 1 for g in asked]
    return {"answered": sum(g["status"] == "completed" for g in asked), "asked": len(asked),
            "cost": sum(rounds) / len(rounds) if rounds else 1.0}


def estimate(goals: dict, items: list, template: dict, cause: dict, now: datetime) -> dict:
    """The numbers and `value` for asking this once more."""
    seen = looks(goals, template["id"], cause)
    past = answered(seen, template["answers"])
    numbers = {**_record(goals, template, now),
               "unsure": entropy(probabilities(template["answers"], past, now)),
               "fresh": changed_since(seen, past, cause, now),
               "depends": _depending(goals, items, _words(template, cause))}
    chance = (numbers["answered"] + 1) / (numbers["asked"] + 2)
    numbers["gain"] = numbers["unsure"] * chance * numbers["fresh"]
    numbers["value"] = numbers["gain"] * (1 + numbers["depends"]) / numbers["cost"]
    usual = Counter(answer for _, answer, _ in past).most_common(1)
    numbers["usual"], numbers["times"] = usual[0] if usual else ("", 0)
    numbers["total"] = len(past)
    return {key: round(n, 4) if isinstance(n, float) else n for key, n in numbers.items()}


def lean(numbers: dict, template_id: str, competence: float, again: bool = False) -> dict:
    """The same numbers with the value leaned by how she is. `again`: she is unsure and this is a
    second look."""
    weight = WRONG_WEIGHT if template_id in WENT_WRONG and competence >= HIGH_COMPETENCE else 1.0
    if again:
        weight *= AGAIN_WEIGHT
    return {**numbers, "value": round(numbers["value"] * weight, 4)}


def second_look(goals: dict, template_id: str, cause: dict) -> bool:
    return template_id in LOOKS_AGAIN or bool(looks(goals, template_id, cause))


def _tools_of(goal: dict) -> tuple:
    from modules.soul.goals import own_goals  # it imports this module
    return own_goals.satisfying_tools(goal)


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


def _expects(numbers: dict) -> str:
    if "gain" not in numbers:  # asked before #159
        return ""
    before = (f"it was {numbers['usual']} {numbers['times']} of {numbers['total']} times"
              if numbers["total"] else "she has no answer to it yet")
    return f"she expects to learn {numbers['gain']:.1f} bits: {before}; "


def explain(goals: dict, template: dict, cause: dict, now: datetime) -> list:
    """Each answer of a question, how often she got it and what she now expects."""
    past = answered(looks(goals, template["id"], cause), template["answers"])
    chances = probabilities(template["answers"], past, now)
    counts = Counter(answer for _, answer, _ in past)
    return [f"  {answer}: {counts[answer]} of {len(past)} times before, expected {chances[answer]:.0%}"
            for answer in template["answers"]]


def sentence(numbers: dict) -> str:
    try:
        return (f"{_expects(numbers)}worth asking {numbers['value']:.2f}: unsure {numbers['unsure']:.2f}, "
                f"{numbers['depends']} of his goals and items depend on it, and its tool answered "
                f"{numbers['answered']} of {numbers['asked']} times before at {numbers['cost']:.1f} round(s) each.")
    except (KeyError, TypeError, ValueError):
        return "worth asking: not readable"
