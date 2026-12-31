"""What lessons say about the action a goal usually files (AUTO-08). Ranking only, no gate."""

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


def _why(character_id: str, entries: list) -> str:
    actions = [(e["tool"], lessons.subject_of(e["tool"], e.get("args"))) for e in entries]
    tool, subject = Counter(actions).most_common(1)[0][0]
    args = entries[actions.index((tool, subject))].get("args")
    expected = lessons.forecast(character_id, tool, args)
    if not (expected and expected["failing"]):
        return ""
    return f"{f'{tool} {subject}'.rstrip()} {lessons.FAILING_NOTE}"
