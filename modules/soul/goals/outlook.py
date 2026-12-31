"""What lessons say about the action a goal usually files (AUTO-08). Ranking only, no gate."""

from collections import Counter
import json

from modules.soul import persistence
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.experience import lessons


def held_back(character_id: str) -> dict:
    """{goal_id: why}, for goals whose most filed action failed its last checked runs."""
    try:
        filed = {}
        for entry in get_action_proposal_store(character_id).list(limit=10 ** 6):
            if entry.get("goal_id"):
                filed.setdefault(entry["goal_id"], []).append(entry)
        return {goal_id: why for goal_id, entries in filed.items()
                if (why := _why(character_id, entries))}
    except (OSError, ValueError):
        return {}


def would_rather(character_id: str) -> dict:
    """{goal_id: her own goal's title}, where hers would rank above his if his did not come first."""
    from modules.soul.goals import goal_selection  # it imports this module
    from modules.soul.goals.goals import UNATTENDED

    try:
        scored = goal_selection.select_goal(
            character_id, drives=_saved_drives(character_id), person_id=UNATTENDED)["candidates"]
    except (OSError, ValueError):
        return {}

    def merit(goal):
        return goal_selection._rank_key(goal)[1:]

    hers = min((goal for goal in scored if goal["own"]), key=merit, default=None)
    if hers is None:
        return {}
    return {goal["goal_id"]: hers["title"] for goal in scored if not goal["own"] and merit(hers) < merit(goal)}


def _saved_drives(character_id: str):
    """Her drives as last saved. Read only; without them goals rank on the rest."""
    try:
        with open(persistence._state_path(character_id), encoding="utf-8") as stream:
            saved = json.load(stream)
    except (OSError, ValueError):
        return None
    return saved.get("drives") if isinstance(saved, dict) else None


def _why(character_id: str, entries: list) -> str:
    actions = [(e["tool"], lessons.subject_of(e["tool"], e.get("args"))) for e in entries]
    tool, subject = Counter(actions).most_common(1)[0][0]
    args = entries[actions.index((tool, subject))].get("args")
    expected = lessons.forecast(character_id, tool, args)
    if not (expected and expected["failing"]):
        return ""
    return f"{f'{tool} {subject}'.rstrip()} {lessons.FAILING_NOTE}"
