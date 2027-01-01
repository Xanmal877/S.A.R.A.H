"""Her answer to a goal of his: yes, later or no, by rule from her soul and mood. No model.

A goal that is not hers carries `word`. Only a yes lets it into a round; a yes stands until the goal ends."""
from datetime import datetime, timedelta
import json
from pathlib import Path

from modules.memory import recall
from modules.soul import bearing, persistence
from modules.soul.goals.goals import NON_TERMINAL_STATUSES, UNATTENDED, get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.mental_state.mental_state import MentalState

RULES = json.loads(Path(__file__).with_name("wants.json").read_text(encoding="utf-8"))
ASKED = "asking you to do something"
SHOWN = {"later": "not now", "no": "no"}


def mind_of(character_id: str, drives=None):
    """Her mind as last saved, with who she is from her soul. Reads only."""
    mind = MentalState()
    mind.character_id = character_id
    persistence.refresh_mental_state(mind, character_id)
    try:
        soul = bearing.load_soul(character_id)
        mind.mbti.from_dict(soul["mbti"])
        mind.enneagram.from_dict(soul["enneagram"])
    except (OSError, ValueError, KeyError):
        pass  # a character without a written soul is answered with the saved one
    if hasattr(drives, "effort"):
        mind.drives = drives
    return mind


def views(character_id: str) -> tuple:
    """(her interests, her dislikes)."""
    try:
        state = get_identity_state(character_id).to_dict()
    except (OSError, ValueError):
        return [], []
    return state["interests"], state["dislikes"]


def about(goal: dict, subjects: list):
    """The first of these the goal's own words name."""
    words = set(recall.terms(f"{goal.get('title', '')} {goal.get('next_action', '')}"))
    return next((s for s in subjects if (named := set(recall.terms(s))) and named <= words), None)


def _mood(mind) -> list:
    return [round(float(getattr(mind.drives, name, 0.0)), 2) for name in ("effort", "stress")]


def room(mind) -> int:
    """How many promises she holds open at most; fewer when tired."""
    rule = RULES["promises"]
    tired = max(0.0, _mood(mind)[0] - rule["tired_from"])
    return max(0, rule["most"] - round(tired * rule["tired_costs"]))


def answer(goal: dict, mind, promised: int, likes: list, dislikes: list) -> tuple:
    """(said, why)."""
    disliked, liked = about(goal, dislikes), about(goal, likes)
    if disliked and not goal.get("checkpoint"):  # she does not drop what she already took on
        return "no", f"she cannot stand {disliked}"
    if bearing.take(bearing._terms(mind), ASKED) == "reluctant" and not liked:
        felt = bearing.mood(mind)
        return "later", "not in the mood" if felt == "at ease" else felt
    if promised >= room(mind):
        return "later", f"she has promised {promised} thing(s) already" if promised else "worn out"
    return "yes", f"she likes {liked}" if liked else "she will"


def given(said: str, why: str, mind=None, now: datetime = None) -> dict:
    return {"said": said, "why": why, "mood": _mood(mind) if mind else [],
            "at": (now or datetime.now()).isoformat(timespec="microseconds")}


def _due_again(word: dict, mind, now: datetime, asked_again: bool) -> bool:
    rule = RULES["again"]
    try:
        age = now - datetime.fromisoformat(word["at"])
    except (KeyError, TypeError, ValueError):
        return True
    if word.get("said") == "no":
        return asked_again or age >= timedelta(days=rule["no_days"])
    changed = any(abs(a - b) >= rule["mood_change"] for a, b in zip(word.get("mood") or [], _mood(mind)))
    return word.get("said") == "later" and (changed or age >= timedelta(hours=rule["later_hours"]))


def _his(goals: list) -> list:
    return [g for g in goals if g.get("origin") != "self" and g["status"] in NON_TERMINAL_STATUSES
            and g.get("person_id") in UNATTENDED]


def settle(character_id: str, mind, *, focus: str = "", now: datetime = None, asked: str = "") -> None:
    """Answer every goal of his that has no answer or is due to be thought over; `asked` was asked
    again just now, and the focused one he ordered."""
    now = now or datetime.now()
    store = get_goal_store(character_id)
    goals = _his(store.list_active(limit=None))
    promised = sum((g.get("word") or {}).get("said") == "yes" for g in goals)
    likes, dislikes = views(character_id)
    for goal in sorted(goals, key=lambda g: (g["goal_id"] != asked, g["created_at"])):
        word = goal.get("word") or {}
        ordered = goal["goal_id"] == focus
        if word.get("said") == "yes" or (word and not ordered
                                         and not _due_again(word, mind, now, goal["goal_id"] == asked)):
            continue
        said, why = (("yes", "he made it an order") if ordered
                     else answer(goal, mind, promised, likes, dislikes))
        promised += said == "yes"
        store.set_fields(goal["goal_id"], word=given(said, why, mind, now))


def label(goal: dict) -> str:
    """"not now: worn out" beside a goal she has not taken on; empty otherwise."""
    word = goal.get("word") or {}
    said = SHOWN.get(word.get("said"))
    return f"{said}: {word.get('why', '')}" if said else ""
