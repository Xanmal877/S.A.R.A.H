"""One weighing of everything she could give a round to (#184). Numbers are in wants.json.

A row is {kind, id, title, pull, parts, why, must}. `pull` is 0..1, the sum of named parts on one scale.
Nothing here asks whose a row is; his weigh more only by what she did: giving her word."""
from datetime import datetime
import json
from pathlib import Path

from modules.hive.config import load_config
from modules.soul import bearing, feelings

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
# What he may configure as a responsibility: the event kinds the runtime itself sees.
KINDS = ("service-failed", "disk-low", "backup-failed", "action-contradicted", "project-problem", "deadline-near")


def responsibility(kind: str, subject: str) -> bool:
    """Whether he listed this in hive_config.json, as "kind" or "kind:subject". None by default."""
    listed = load_config().get("responsibilities")
    return (kind in KINDS and isinstance(listed, list)
            and any(entry in (kind, f"{kind}:{subject}") for entry in listed))


def row(kind: str, key: str, title: str, parts: dict, must: bool = False) -> dict:
    parts = {name: round(value, 4) for name, value in parts.items() if value}
    pull = round(max(0.0, min(1.0, sum(parts.values()))), 4)
    why = ", ".join(f"{name} {value:+.2f}" for name, value in sorted(parts.items(), key=lambda p: -abs(p[1]))[:2])
    return {"kind": kind, "id": key, "title": title, "pull": pull, "parts": parts, "why": why, "must": must}


def rank(rows: list, current: str = "") -> list:
    """Best first: a configured responsibility, then the highest pull; equals keep the order given."""
    return sorted(rows, key=lambda r: (not r["must"], -(r["pull"] + (RULES["stay"] if r["id"] == current else 0))))


def best(rows: list, current: str = ""):
    """The row that gets the round; None when nothing calls loudly enough, which is a good round."""
    first = next(iter(rank(rows, current)), None)
    return first if first and (first["must"] or first["pull"] >= RULES["threshold"]) else None


def _value(drives, name: str) -> float:
    value = drives.get(name) if isinstance(drives, dict) else getattr(drives, name, None)
    return max(0.0, min(1.0, float(value))) if isinstance(value, (int, float)) else 0.0


def _mood(drives) -> dict:
    return {"tired": RULES["tired"] * max(0.0, _value(drives, "effort") - 0.4),
            "on edge": RULES["edgy"] * _value(drives, "stress")}


def _him(mind) -> float:
    """How she feels about him now, for anything of his."""
    return sum(RULES["him"].get(r["feeling"], 0.0) for r in feelings.sound(getattr(mind, "feelings", None)))


def thing(kind: str, key: str, title: str, mind=None, must: bool = False) -> dict:
    """Something that is not a goal: noticed, due, said, free, company or story."""
    drives = getattr(mind, "drives", None)
    parts = {"kind of thing": RULES["base"][kind],
             "drive": RULES["soul"]["other"] * _value(drives, RULES["drive"][kind]), **_mood(drives)}
    if kind in ("due", "said"):
        parts["how she feels about him"] = _him(mind)
    return row(kind, key, title, parts, must)


def _soul(mind, rule: dict) -> float:
    """What this kind of thing is worth to who she is: a loyal soul feels a promise, a curious one a question."""
    terms = bearing._terms(mind) if hasattr(mind, "enneagram") else {}
    return rule["most"] * sum(share * terms.get(name, 0.5) for name, share in rule["by"].items())


def _just(goal: dict, worked: str, now: datetime) -> float:
    """She looked at it a moment ago; with no step or open question to go on with, looking again
    finds nothing new."""
    rule = RULES["just"]
    try:
        hours = (now - datetime.fromisoformat(worked)).total_seconds() / 3600
    except (TypeError, ValueError):
        return 0.0
    most = rule["step" if goal.get("steps") or goal.get("question") else "no_step"]
    return most * max(0.0, 1 - max(0.0, hours) / rule["hours"])


def _waited(goal: dict, worked: str, now: datetime) -> float:
    """Grows with the time since she last did something for a promise."""
    rule = RULES["waited"]
    try:
        since = max(filter(None, (worked, goal["word"].get("at"), goal.get("created_at"))))
        days = (now - datetime.fromisoformat(since)).total_seconds() / 86400
    except (TypeError, ValueError):
        return 0.0
    return min(rule["most"], rule["a_day"] * max(0.0, days - rule["after_days"]))


def goal(found: dict, *, fit: float, drives=None, mind=None, now: datetime = None, worked: str = "",
         liked: bool = False, disliked: bool = False, held: bool = False, due: str = "",
         must: bool = False) -> dict:
    """A promise, a goal of her own or a question of hers, all by the same parts."""
    promise = (found.get("word") or {}).get("said") == "yes"
    parts = {"a goal": RULES["base"]["goal"], "drive": RULES["soul"]["goal"] * fit,
             "priority": RULES["priority"] * (found.get("priority", 3) - 3),
             "not begun": RULES["unbegun"] if (
                 found.get("status") == "proposed" and not found.get("template") and not promise) else 0.0,
             "worth": RULES["worth"] * min(1.0, (found.get("worth") or {}).get("value", 0.0) / 2),
             "she likes it": RULES["likes"] if liked else 0.0,
             "she dislikes it": RULES["dislikes"] if disliked else 0.0, **_mood(drives),
             "it failed lately": RULES["failed"] if held else 0.0,
             "new": 0.0 if found.get("checkpoint") else RULES["new"],
             "just looked at it": _just(found, worked, now or datetime.now()),
             "she wonders": _soul(mind, RULES["wonders"]) if found.get("question") else 0.0,
             "time": RULES[due] if due else 0.0}
    if promise:
        parts["her word"] = _soul(mind, RULES["word"])
        parts["waiting"] = _waited(found, worked, now or datetime.now())
    if found.get("origin") != "self":  # only how she feels about him; never a rank
        parts["how she feels about him"] = _him(mind)
    kind = "promise" if promise else "question" if found.get("question") and not found.get("checkpoint") else "hers"
    return row(kind, found.get("goal_id", ""), found.get("title", ""), parts, must)
