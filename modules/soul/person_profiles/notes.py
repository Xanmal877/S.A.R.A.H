"""One relationship note, addressed by its id, so the operator can correct or remove it (SOUL-09).

The functions take profiles as stored; a changed note's old text is not kept."""
from datetime import datetime
import hashlib
import secrets

from modules import edits
from modules.memory import local_mark
from modules.soul.identity_state import opinions as rules


def new_id() -> str:
    return secrets.token_hex(4)


def with_ids(person_id, notes) -> list:
    """Give notes from before ids one that stays the same until it is saved."""
    seen = {}
    for note in notes:
        if "id" not in note:
            what = repr([person_id, note.get("note"), note.get("source"), note.get("recorded_at")])
            seen[what] = seen.get(what, 0) + 1
            note["id"] = hashlib.sha256(f"{what}{seen[what]}".encode()).hexdigest()[:8]
    return notes


def _corrected(old, text) -> dict:
    record = {"note": text, "source": "operator", "source_kind": "user_stated", "confidence": 1.0,
              "recorded_at": datetime.now().isoformat(), "id": old["id"],
              "revision": old.get("revision", 0) + 1}
    if old.get(local_mark.FIELD):
        record[local_mark.FIELD] = True
    return record


def _check_seen(note, text, expect):
    now = note.get("revision", 0)
    if expect is not None and expect != now:
        yours = "remove it" if text is None else f"'{text}'"
        raise ValueError(f"Changed since you saw it (revision {expect}, now {now}). It now says: "
                         f"'{note.get('note')}'. Yours: {yours}. Nothing was changed.")


def held(note) -> tuple:
    return note.get("revision", 0), note.get("note")


def noted(people, number):
    """The note with this id as it is now, or None."""
    for person_id, profile in people.items():
        for note in with_ids(person_id, [dict(row) for row in profile.get("relationship_notes", [])]):
            if note["id"] == number:
                return note
    return None


def _keep_away(profile, old, text):
    """What he removed or replaced is not noted again by her; kept by hash, without its words."""
    if text is None or rules.words(text) != rules.words(old.get("note")):
        rules.forbid(profile, "note", old.get("note"), "")
    if text is not None:
        rules.allow(profile, "note", text)


def change(people, number, text, expect=None, seen=None) -> bool:
    """Correct the note with this id, or remove it when `text` is None."""
    for person_id, profile in people.items():
        notes = with_ids(person_id, profile.get("relationship_notes", []))
        for at, note in enumerate(notes):
            if note["id"] == number:
                _check_seen(note, text, expect)
                edits.unchanged(seen, held(note), "remove it" if text is None else f"'{text}'")
                _keep_away(profile, note, text)
                notes[at:at + 1] = [] if text is None else [_corrected(note, text)]
                return True
    return False
