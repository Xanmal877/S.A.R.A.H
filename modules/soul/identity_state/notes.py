"""The notes in her identity record, addressed by id so that he can correct or remove them (SOUL-09).

The functions taking `state` change the identity dictionary inside one locked edit."""
from datetime import datetime
import hashlib

from modules.memory import local_mark
from modules.soul.identity_state import opinions as rules


def with_ids(rows) -> list:
    """(id, note) pairs. A note from before ids has one that stays the same until it is changed."""
    seen, found = {}, []
    for row in rows:
        if not isinstance(row, dict):
            continue
        what = repr([row.get("note"), row.get("timestamp")])
        seen[what] = seen.get(what, 0) + 1
        number = row.get("id") or hashlib.sha256(f"{what}{seen[what]}".encode()).hexdigest()[:8]
        found.append((number, row))
    return found


def find(state, number):
    return next((row for found, row in with_ids(state["relationship_notes"]) if found == number), None)


def _end(state, number, old, **ended):
    past = state.setdefault("note_history", {}).setdefault(number, [])
    past.append(dict(old, id=number, ended_at=datetime.now().isoformat(), **ended))
    del past[:-rules.MAX_HISTORY]


def _corrected(old, number, text, reason) -> dict:
    row = {"note": text, "timestamp": datetime.now().isoformat(), "id": number,
           "by": rules.OWNER, "owner_reason": reason}
    if old.get(local_mark.FIELD):
        row[local_mark.FIELD] = True
    return row


def change(state, action, number, text, reason):
    """Correct (with `text`) or remove one note; a sentence when there is none, else None."""
    old = find(state, number)
    if old is None:
        return f"No note '{number}'."
    rows = state["relationship_notes"]
    at = next(index for index, row in enumerate(rows) if row is old)
    _end(state, number, old, **({} if action == "correct" else {"ended_why": reason}))
    if rules.words(text) != rules.words(old.get("note")):
        rules.forbid(state, "note", old.get("note"), "")
    rules.bump(state, "note", number)
    rows[at:at + 1] = [_corrected(old, number, text, reason)] if action == "correct" else []
    if action == "correct":
        rules.allow(state, "note", text)


def erase(state, quoted):
    """Forgetting: notes and earlier wordings that quote the erased words."""
    def holds(row):
        return any(quoted(row.get(part)) for part in ("note", "owner_reason", "ended_why"))

    rows = state.get("relationship_notes", [])
    rows[:] = [row for row in rows if not (holds(row) if isinstance(row, dict) else quoted(row))]
    for number, past in list(state.get("note_history", {}).items()):
        past[:] = [row for row in past if not holds(row)]
        if not past:
            del state["note_history"][number]
