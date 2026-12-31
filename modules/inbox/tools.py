"""Her three inbox tools. They act on the inbox of whoever is talking and take no person.

A round with no caller can only read the operator's list. Dropping, editing and
reopening are the operator's (`sarah_ctl.py inbox`)."""
from datetime import date
import re

from modules.inbox import store, view
from modules.memory import provenance, recall
from modules.inbox import schedule, store, view
from modules.memory import local_mark, provenance, recall
from modules.redaction import redact
from modules.soul.identity_state.identity_state import active_character_id, active_person_id

LIST_LIMIT = 20
_FINISHED = re.compile(r"\b(done|did|finish\w*|complet\w*|tick\w*|cross\w*|handled|sorted|yes|yep|yeah)\b", re.IGNORECASE)
NO_CALLER = "Refused: nobody is talking, and an inbox is only changed by the person it belongs to."


def add_inbox_item(text: str, kind: str = "task", project: str = "", priority: str = "normal",
                   due: str = "", next_step: str = "", at: str = ""):
    person = active_person_id.get()
    if not person:
        return NO_CALLER
    try:
        item, added = store.add(
            active_character_id.get(), person, redact(text), source="chat", kind=kind,
            project=redact(project), priority=priority, due=due, next_step=redact(next_step), at=at)
    except (OSError, ValueError) as e:
        return f"Error: not added: {e}"
    said = "Added to the inbox" if added else "Already in the inbox, not added twice"
    return f"{said}: {view.line(item, date.today().isoformat())}{_ring_note(item, at, person)}"


def _ring_note(item, at, person) -> str:
    """What she has to say when a time was asked for and nothing may ring."""
    wanted = store.parse_at(at)
    if not wanted:
        return ""
    if item.get("at", "") != wanted:
        return "\nThe time was not changed; only the operator can do that."
    if person != store.OPERATOR:
        return "\nReminders only reach the owner's desktop, so nothing will ring."
    try:
        on = schedule.load(active_character_id.get())["reminders"]
    except (OSError, ValueError):
        return "\nThe reminder settings are unreadable, so nothing will ring."
    return "" if on else "\nReminders are off, so nothing will ring; `sarah_ctl.py inbox remind on` turns them on."


def list_inbox(project: str = "", limit: int = LIST_LIMIT):
    person = active_person_id.get() or store.OPERATOR
    try:
        rows = store.items(active_character_id.get(), person)
    except (OSError, ValueError) as e:
        return f"Error: the inbox could not be read: {e}"
    today = date.today().isoformat()
    seen = local_mark.visible(rows)
    kept = sum(item["state"] == "open" for item in rows if local_mark.hidden(item))
    found = view.ordered(seen, today, project)
    if not found:
        return local_mark.with_note("No open items in the inbox.", kept, "inbox item", "inbox items")
    shown = found[:max(1, min(limit, LIST_LIMIT))]
    lines = [view.line(item, today) for item in shown]
    if len(found) > len(shown):
        lines.append(f"({len(found) - len(shown)} more open items)")
    return local_mark.with_note("\n".join(lines), kept, "inbox item", "inbox items")


def _asked_to_finish(item) -> bool:
    """The caller's own message names the item or says something is done: text read elsewhere cannot."""
    said = " ".join(map(str, provenance.caller_words.get()))
    named = set(recall.terms(said)) & {*recall.terms(item["text"]), str(item["id"])}
    return bool(named or _FINISHED.search(said))


def complete_inbox_item(item_id: int):
    person = active_person_id.get()
    if not person:
        return NO_CALLER
    character = active_character_id.get()
    try:
        item = next((row for row in store.items(character, person) if row["id"] == item_id), None)
        if item is not None and not _asked_to_finish(item):
            return "Refused: they have not said this is done. Ask them first."
        item = store.change(character, person, item_id, {"state": "done"}, by="chat", only_from=("open",))
    except (OSError, ValueError) as e:
        return f"Error: not completed: {e}"
    return f"Done: {view.line(item, date.today().isoformat())}"
