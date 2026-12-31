"""One relationship note, addressed by its id, so the operator can correct or remove it (SOUL-09).

The functions take profiles as stored; a changed note's old text is not kept."""
from datetime import datetime
import hashlib
import secrets

from modules.memory import local_mark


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
              "recorded_at": datetime.now().isoformat(), "id": old["id"]}
    if old.get(local_mark.FIELD):
        record[local_mark.FIELD] = True
    return record


def change(people, number, text) -> bool:
    """Correct the note with this id, or remove it when `text` is None."""
    for person_id, profile in people.items():
        notes = with_ids(person_id, profile.get("relationship_notes", []))
        for at, note in enumerate(notes):
            if note["id"] == number:
                notes[at:at + 1] = [] if text is None else [_corrected(note, text)]
                return True
    return False
