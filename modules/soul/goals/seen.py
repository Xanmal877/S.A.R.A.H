"""An edit made from what somebody saw is refused when what it touches has changed since (SOUL-13).

A goal's revision is the number of changes in its history, so a goal never changed is at 0."""
from contextlib import contextmanager
from contextvars import ContextVar

# What each action of the owner's writes; a change to anything else does not stand in its way.
TOUCHES = {"focus": ("status", "paused"), "pause": ("paused", "status"), "resume": ("paused", "status"),
           "drop": ("status", "title"), "done": ("status", "title"), "under": ("parent", "status"),
           "out": ("parent", "status"), "steps": ("steps", "status")}
_guard: ContextVar = ContextVar("goal_seen_guard", default=None)


class Changed(ValueError):
    pass


def revision(goal) -> int:
    return max(len(goal.get("history") or []) - 1, 0)


def _fields(row) -> set:
    if row.get("action") == "content":
        return {change["field"] for change in row.get("changes", [])}
    if row.get("action") == "set":
        return set(row.get("new") or {})
    return {row.get("field") or ("steps" if row.get("action") == "steps" else "parent")}


def _as_seen(goal, field, expect):
    """The value at revision `expect`, from the history."""
    history = goal.get("history") or []
    for row in history[expect + 1:]:
        if row.get("field") == field and "old" in row:
            return row["old"]
        for change in row.get("changes", []):
            if change["field"] == field:
                return change["old"]
    for row in reversed(history[:expect + 1]):
        new = row.get("new")
        if isinstance(new, dict) and field in new:
            return new[field]
        if row.get("field") == field:
            return new
    return None


def check(goal, action, expect):
    if goal is None or expect is None:
        return
    now = revision(goal)
    if expect == now:
        return
    changed = set().union(*map(_fields, (goal.get("history") or [])[expect + 1:]))
    touched = [field for field in TOUCHES.get(action, ()) if field in changed]
    if 0 <= expect < now and not touched:
        return
    values = "; ".join(f"{field} was '{_as_seen(goal, field, expect)}', is now '{goal.get(field)}'" for field in touched)
    raise Changed(f"Changed since you saw it (revision {expect}, now {now}): {values or 'nothing to compare'}. "
                  f"Yours: {action}. Nothing was changed.")


@contextmanager
def expecting(goal_id, action, expect):
    """Check again at the first write of this goal's store, which holds its lock."""
    token = _guard.set(None if expect is None else [(goal_id, action, expect)])
    try:
        yield
    finally:
        _guard.reset(token)


def before_save(load):
    armed = _guard.get()
    if armed:
        goal_id, action, expect = armed[0]
        check(load().get(goal_id), action, expect)
        armed.clear()
