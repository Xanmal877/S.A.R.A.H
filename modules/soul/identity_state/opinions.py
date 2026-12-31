"""What an opinion is (SOUL-07): its kind and what it rests on."""
from modules.memory import local_mark

KINDS = ("fact", "view", "taste", "unsure")


def _fact(character, number):
    from modules.memory.semantic_memory import get_semantic_store  # it imports identity_state
    return get_semantic_store(character).get_fact(number)


def _episode(character, number):
    from modules.memory.episodic_memory import get_episodic_store  # it imports identity_state
    return get_episodic_store(character).get_by_id(number)


SOURCES = {"fact": _fact, "episode": _episode}  # "fact:12" or "episode:7"


def kind_of(row) -> str:
    return row.get("kind") if row.get("kind") in KINDS else "unsure"


def _record(character, person, rests_on):
    """The stored fact or episode this caller may rest on, or None."""
    name, _, number = str(rests_on).strip().lower().partition(":")
    if name not in SOURCES or not (number.isascii() and number.isdigit() and len(number) < 12):
        return None
    record = SOURCES[name](character, int(number))
    if record is None or record.get("person_id") not in (None, person):
        return None
    if record.get("status", "active") != "active" or local_mark.hidden(record):
        return None
    if record.get(local_mark.FIELD):
        local_mark.turn_on()
    return {"basis": f"{name}:{int(number)}", "recorded_at": record.get("created_at")}


def classify(character, person, kind, rests_on) -> tuple:
    """(kind, basis, when the source was recorded, notes for the writer)."""
    notes = []
    kind = str(kind or "unsure").strip().lower()
    if kind not in KINDS:
        notes.append(f"That is not a kind ({', '.join(KINDS)}): stored as 'unsure'.")
        kind = "unsure"
    source = _record(character, person, rests_on) if rests_on else None
    if rests_on and source is None:
        notes.append("No source like that was found (use fact:<id> or episode:<id>).")
    if kind == "fact" and source is None:
        notes.append("A fact needs a source: stored as 'view'.")
        kind = "view"
    source = source or {"basis": "", "recorded_at": None}
    return kind, source["basis"], source["recorded_at"], notes
