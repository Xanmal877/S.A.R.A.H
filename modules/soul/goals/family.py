"""Parent and child goals (#142): one person, two levels. Only the child stores the link."""
from datetime import datetime

from modules.memory.json_file_store import locked_json

MAX_CHILDREN = 20
_ENDED = ("completed", "abandoned")
_SELF = "self"  # own_goals.SELF; that module imports the store, which imports this one


def _open(goal: dict) -> bool:
    return goal["status"] not in _ENDED


def _children(goals: dict) -> dict:
    found = {}
    for goal in goals.values():
        if goal.get("parent"):
            found.setdefault(goal["parent"], []).append(goal)
    return found


def _seen(goals: dict, children: dict, goal: dict) -> dict:
    view = dict(goal)
    parent = goals.get(goal.get("parent"))
    if parent and parent.get("paused") and _open(parent) and _open(goal):
        view.update(paused=True, paused_by=parent["goal_id"],
                    paused_at=max(goal.get("paused_at", ""), parent.get("paused_at", "")))
    rows = children.get(goal["goal_id"])
    if rows:
        view["parts"] = {"done": sum(row["status"] == "completed" for row in rows),
                         "open": sum(map(_open, rows)), "total": len(rows)}
    return view


def seen_all(goals: dict) -> dict:
    """The goals as readers see them: a parent with its count, a child of a paused one paused.
    Nothing here is saved."""
    children = _children(goals)
    return {goal_id: _seen(goals, children, goal) for goal_id, goal in goals.items()}


def seen(goals: dict, goal_id: str):
    goal = goals.get(goal_id)
    return None if goal is None else _seen(goals, _children(goals), goal)


def has_open(goals: dict, goal_id: str) -> bool:
    return any(map(_open, _children(goals).get(goal_id, ())))


def progress(goal: dict) -> str:
    """For a view of a parent: the count, and what it waits for once nothing under it is open."""
    parts = goal["parts"]
    said = f"{parts['done']} of {parts['total']} goals done"
    if parts["open"] or not _open(goal) or goal.get("origin") == _SELF:
        return said
    return f"{said}; all under it ended, waits for you"


def _note(goal: dict, action: str, parent_id: str, actor: str) -> None:
    now = datetime.now().isoformat(timespec="microseconds")
    goal["updated_at"] = now
    goal["history"].append({"at": now, "action": action, "new": parent_id, "source": actor})


def _refusal(goals: dict, child: dict, parent: dict) -> str:
    child_id, parent_id = child["goal_id"], parent["goal_id"]
    rows = _children(goals)
    if child_id == parent_id:
        return "A goal cannot be under itself."
    if child.get("person_id") != parent.get("person_id"):
        return "Those goals belong to different people."
    if child.get("parent") == parent_id:
        return f"{child_id} is already under {parent_id}."
    if child.get("parent"):
        return f"{child_id} is already under {child['parent']}; take it out first."
    if parent.get("parent") == child_id:
        return f"{parent_id} is under {child_id}; that would be a circle."
    if parent.get("parent"):
        return f"{parent_id} is itself under {parent['parent']}; goals go two levels deep at most."
    if child_id in rows:
        return f"{child_id} has goals under it; goals go two levels deep at most."
    if len(rows.get(parent_id, ())) >= MAX_CHILDREN:
        return f"{parent_id} already has {MAX_CHILDREN} goals under it."
    return ""


def under(store, child_id: str, parent_id: str, actor: str) -> None:
    with locked_json(store.storage_path):
        goals = store._load()
        for goal_id in (child_id, parent_id):
            if goal_id not in goals or not _open(goals[goal_id]):
                raise ValueError(f"No open goal with id '{goal_id}'.")
        child = goals[child_id]
        refused = _refusal(goals, child, goals[parent_id])
        if refused:
            raise ValueError(refused)
        child["parent"] = parent_id
        _note(child, "under", parent_id, actor)
        store._save(goals)


def take_out(store, child_id: str, actor: str) -> str:
    """The parent it was under."""
    with locked_json(store.storage_path):
        goals = store._load()
        parent_id = goals.get(child_id, {}).get("parent")
        if not parent_id:
            raise ValueError(f"{child_id} is not under another goal.")
        del goals[child_id]["parent"]
        _note(goals[child_id], "out", parent_id, actor)
        store._save(goals)
    settle(store, parent_id)
    return parent_id


def settle(store, parent_id: str) -> None:
    """Her own parent closes once everything under it ended; anyone else's waits for them."""
    goals = store._load()
    parent = seen(goals, parent_id)
    if (not parent or not _open(parent) or parent.get("origin") != _SELF or parent.get("paused")
            or "parts" not in parent or parent["parts"]["open"]):
        return
    if parent["parts"]["done"]:
        store.complete_goal(parent_id, f"All goals under it ended: {progress(parent)}.", audit_actor=_SELF)
    else:
        store.abandon_goal(parent_id, "No goal under it was done.", audit_actor=_SELF)


def ended(store, goal: dict) -> None:
    """A parent that ended lets its open children go; a child that ended may close her parent."""
    goal_id = goal["goal_id"]
    with locked_json(store.storage_path):
        goals = store._load()
        left = [g for g in _children(goals).get(goal_id, ()) if _open(g)]
        for child in left:
            del child["parent"]
            if goal.get("paused"):  # dropping a paused goal starts nothing
                child.update(paused=True, paused_at=goal.get("paused_at", ""))
            _note(child, "out", goal_id, _SELF)
        if left:
            store._save(goals)
    if goal.get("parent"):
        settle(store, goal["parent"])
