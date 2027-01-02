"""What she found out for a goal of his: kept until she has told him, once for each answer."""
from modules.soul.goals.commitment import edit_state, read_state

KEY, MOST = "found_for_him", 50


def keep(character: str, goal: dict, answer: str, local: bool) -> bool:
    """True when this is news: the first answer, or another one than last time."""
    with edit_state(character) as state:
        rows = state.setdefault(KEY, {})
        before = rows.pop(goal["goal_id"], None)
        fresh = before is None or before["answer"] != answer
        rows[goal["goal_id"]] = {"title": goal["title"], "answer": answer, "local": bool(local), "told": False} \
            if fresh else before
        for old in list(rows)[:-MOST]:
            del rows[old]
    return fresh


def untold(character: str, local: bool) -> list:
    """(goal id, his goal, the answer) he has not heard; what is local-only stays from a cloud model."""
    rows = read_state(character).get(KEY) or {}
    return [(key, row["title"], row["answer"]) for key, row in rows.items()
            if not row["told"] and (local or not row["local"])]


def told(character: str, keys: list) -> None:
    with edit_state(character) as state:
        for key in keys:
            if key in state.get(KEY, {}):
                state[KEY][key]["told"] = True
