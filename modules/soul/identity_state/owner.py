"""The owner's four changes (SOUL-09): correct, remove, accept, decline.

Only the command line and the panel call this; no model tool reaches it. What he changes is
marked as his. The audit log gets the event, never the text."""
from datetime import datetime

from modules import audit_log, edits
from modules.memory import local_mark
from modules.soul.identity_state import notes, opinions as rules
from modules.soul.identity_state.identity_state import get_identity_state

FIELDS = {"interest": "interests", "dislike": "dislikes"}
NEEDS_REASON = ("correct", "remove")


def _his(row, previous, reason) -> dict:
    """A row the owner put in force; a local-only mark it came with stays."""
    new = dict(row, by=rules.OWNER, owner_reason=reason, updated_at=datetime.now().isoformat())
    if previous.get(local_mark.FIELD):
        new[local_mark.FIELD] = True
    return new


def _correct_opinion(state, topic, text, reason, kind):
    old = state["opinions"].get(topic)
    if old is None and not rules.was_removed(state, "opinion", topic):
        return f"No opinion on '{topic}'."
    old = old or {}
    row = {"opinion": text, "reasoning": "", "basis": "", "kind": kind or rules.kind_of(old)}
    rules.replace(state, topic, _his(row, old, reason))
    rules.allow(state, "opinion", topic)
    if "waiting" in state:
        rules.drop_waiting(state, lambda w: (w["topic"], rules.words(w["opinion"])) != (topic, rules.words(text)))


def _remove_opinion(state, topic, reason):
    old = state["opinions"].pop(topic, None)
    if old is None:
        return f"No opinion on '{topic}'."
    rules.remember(state, topic, dict(old, ended_why=reason))
    rules.bump(state, "opinion", topic)
    rules.forbid(state, "opinion", topic, old.get("basis", ""))
    if "waiting" in state:
        rules.drop_waiting(state, lambda w: w["topic"] != topic)


def _change_listed(state, field, value, text, reason):
    """Correct an interest or dislike (with `text`) or remove it (without)."""
    values = state[FIELDS[field]]
    if value not in values and not (text and rules.was_removed(state, field, value)):
        return f"No {field} '{value}'."
    marks = state.get(local_mark.FIELD, {}).get(FIELDS[field], [])
    marked = value in marks
    at = values.index(value) if value in values else len(values)
    values[at:at + 1] = [text] if text and (text == value or text not in values) else []
    marks[:] = [mark for mark in marks if mark != value]
    rules.undate(state, FIELDS[field], value)
    before = rules.revision(state, field, value)
    rules.bump(state, field, value)
    if text and rules.words(text) != rules.words(value):
        rules.bump(state, field, text, before)
    if rules.words(text) != rules.words(value):
        rules.forbid(state, field, value, "")
    if text:
        rules.allow(state, field, text)
        rules.date(state, FIELDS[field], text, rules.OWNER, reason)
        if marked and text not in marks:
            state.setdefault(local_mark.FIELD, {}).setdefault(FIELDS[field], []).append(text)


def _decide(state, action, number, reason):
    row = next((w for w in state.get("waiting", []) if w["id"] == number), None)
    if row is None:
        return f"No waiting change '{number}'."
    rules.drop_waiting(state, lambda w: w["id"] != number)
    if action == "decline":
        return
    topic = row["topic"]
    old = state["opinions"].get(topic, {})
    new = {key: row[key] for key in ("opinion", "reasoning", "kind", "basis")}
    rules.replace(state, topic, _his(new, row if row.get(local_mark.FIELD) else old, reason))
    rules.allow(state, "opinion", topic)


def _apply(state, action, field, name, text, reason, kind):
    """A sentence saying why nothing changed, or None."""
    if action in ("accept", "decline"):
        return _decide(state, action, name, reason)
    if field == "note":
        return notes.change(state, action, name, text, reason)
    if field != "opinion":
        return _change_listed(state, field, name, text, reason)
    if action == "correct":
        return _correct_opinion(state, name, text, reason, kind)
    return _remove_opinion(state, name, reason)


def _held(state, field, name):
    """The wording in force, or None."""
    if field == "note":
        row = notes.find(state, name)
        return None if row is None else row.get("note")
    if field == "opinion":
        return state["opinions"].get(name, {}).get("opinion")
    return name if name in state[FIELDS[field]] else None


def _target(state, action, field, name) -> tuple:
    """(field, name) of the entry an action changes; a waiting change names its topic."""
    if action != "accept":
        return field, name
    row = next((w for w in state.get("waiting", []) if w["id"] == name), None)
    return ("opinion", row["topic"]) if row else (field, name)


def noted(character, action, name, field="opinion") -> int:
    """The revision a command sees when it starts."""
    state = get_identity_state(character).to_dict()
    return rules.revision(state, *_target(state, action, field, name))


_GONE = " It had already been removed or replaced; yours was added."


def _was(state, field, name) -> str:
    """What a change replaces, said after it."""
    if field == "note":
        row = notes.find(state, name)
        if row is None:
            return ""
        who = "set by you" if row.get("by") == rules.OWNER else "set by her"
        return edits.replaced(row.get("note"), who, row.get("timestamp"))
    if field == "opinion":
        row = state["opinions"].get(name, {})
        if not row and rules.was_removed(state, field, name):
            return _GONE
        who = "set by you" if row.get("by") == rules.OWNER else "set by her"
        return edits.replaced(row.get("opinion"), who, row.get("updated_at"))
    if name not in state[FIELDS[field]]:
        return _GONE if rules.was_removed(state, field, name) else ""
    row = state.get("added", {}).get(FIELDS[field], {}).get(name, {})
    who = {rules.OWNER: "set by you", "her": "set by her"}.get(row.get("by"), "")
    return edits.replaced(name, who, row.get("at"))


def _stale(state, action, field, name, text, expect):
    """The refusal of an edit made from an older revision, with both values, or None."""
    if expect is None or action == "decline":
        return None
    field, name = _target(state, action, field, name)
    now = rules.revision(state, field, name)
    if now == expect:
        return None
    held = _held(state, field, name)
    is_now = "removed" if held is None else f"'{held}'"
    yours = {"correct": f"'{text}'", "remove": "remove it"}.get(action, "accept the waiting change")
    return (f"Changed since you saw it (you saw revision {expect}). It is now revision {now}: {is_now}. "
            f"Yours: {yours}. Nothing was changed.")


DONE = {"correct": "Corrected.", "remove": "Removed.", "accept": "Accepted.", "decline": "Declined."}


def change(character, action, name, *, field="opinion", text="", reason="", kind="",
           expect=None) -> tuple:
    """(done, sentence). `name` is the topic or value; for accept and decline the waiting id."""
    text, reason = text.strip(), reason.strip()
    if action in NEEDS_REASON and not reason:
        return False, "Give a reason. Nothing was changed."
    if action == "correct" and not text:
        return False, "Give the new wording. Nothing was changed."
    with get_identity_state(character)._edit() as state:
        was = _was(state, field, name) if action in NEEDS_REASON else ""
        refused = _stale(state, action, field, name, text, expect) or _apply(
            state, action, field, name, text if action == "correct" else "", reason, kind)
    if refused:
        return False, refused
    if action == "remove":
        from modules.memory import forget_record  # the memory stores import this package
        forget_record.note(character, "identity", [name], field)
    subject = "waiting change" if action in ("accept", "decline") else field
    audit_log.note("identity.changed", subject, action, "operator")
    return True, DONE[action] + was
