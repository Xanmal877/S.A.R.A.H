"""What lessons say about the action a goal usually files (AUTO-08), and the order she would take goals in."""

from collections import Counter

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


def order(character_id: str) -> dict:
    """{goal_id: its place, pull and two strongest parts}, as she would weigh them now."""
    from modules.soul.goals import goal_selection, word  # goal_selection imports this module
    from modules.soul.goals.goals import UNATTENDED

    try:
        mind = word.mind_of(character_id)
        scored = goal_selection.select_goal(
            character_id, drives=mind.drives, mind=mind, person_id=UNATTENDED)["candidates"]
    except (OSError, ValueError):
        return {}
    return {goal["goal_id"]: f"{place} of {len(scored)}, pull {goal['pull']:.2f} ({goal['why']})"
            for place, goal in enumerate(scored, 1)}


def _why(character_id: str, entries: list) -> str:
    actions = [(e["tool"], lessons.subject_of(e["tool"], e.get("args"))) for e in entries]
    tool, subject = Counter(actions).most_common(1)[0][0]
    args = entries[actions.index((tool, subject))].get("args")
    expected = lessons.forecast(character_id, tool, args)
    if not (expected and expected["failing"]):
        return ""
    return f"{f'{tool} {subject}'.rstrip()} {lessons.FAILING_NOTE}"
