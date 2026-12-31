"""Her three inbox tools. They act on the inbox of whoever is talking and take no person.

A round with no caller can only read the operator's list. Dropping, editing and
reopening are the operator's (`sarah_ctl.py inbox`)."""
from datetime import date

from modules.inbox import store, view
from modules.redaction import redact
from modules.soul.identity_state.identity_state import active_character_id, active_person_id

LIST_LIMIT = 20
NO_CALLER = "Refused: nobody is talking, and an inbox is only changed by the person it belongs to."


def add_inbox_item(text: str, kind: str = "task", project: str = "", priority: str = "normal",
                   due: str = "", next_step: str = ""):
    person = active_person_id.get()
    if not person:
        return NO_CALLER
    try:
        item, added = store.add(
            active_character_id.get(), person, redact(text), source="chat", kind=kind,
            project=redact(project), priority=priority, due=due, next_step=redact(next_step))
    except (OSError, ValueError) as e:
        return f"Error: not added: {e}"
    said = "Added to the inbox" if added else "Already in the inbox, not added twice"
    return f"{said}: {view.line(item, date.today().isoformat())}"


def list_inbox(project: str = "", limit: int = LIST_LIMIT):
    person = active_person_id.get() or store.OPERATOR
    try:
        rows = store.items(active_character_id.get(), person)
    except (OSError, ValueError) as e:
        return f"Error: the inbox could not be read: {e}"
    today = date.today().isoformat()
    found = view.ordered(rows, today, project)
    if not found:
        return "No open items in the inbox."
    shown = found[:max(1, min(limit, LIST_LIMIT))]
    lines = [view.line(item, today) for item in shown]
    if len(found) > len(shown):
        lines.append(f"({len(found) - len(shown)} more open items)")
    return "\n".join(lines)


def complete_inbox_item(item_id: int):
    person = active_person_id.get()
    if not person:
        return NO_CALLER
    try:
        item = store.change(active_character_id.get(), person, item_id, {"state": "done"},
                            by="chat", only_from=("open",))
    except (OSError, ValueError) as e:
        return f"Error: not completed: {e}"
    return f"Done: {view.line(item, date.today().isoformat())}"
