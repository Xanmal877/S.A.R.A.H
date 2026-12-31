"""What an opinion is (SOUL-07, SOUL-13): its kind, what it rests on, and what happens when
a new one disagrees. The present one stays; the new one waits unless it is her own change of
mind, with a reason and a source recorded after the present opinion was formed. One the
owner set is never replaced by her.

The functions taking `state` change the identity dictionary inside one locked edit."""
from datetime import datetime
import hashlib
import secrets

from modules.memory import local_mark

KINDS = ("fact", "view", "taste", "unsure")
MAX_WAITING = 20
MAX_HISTORY = 10
MAX_WHY = 200
MAX_ALSO = 5
OWNER = "owner"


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
    return {"basis": f"{name}:{int(number)}", "recorded_at": record.get("created_at") or record.get("recorded_at")}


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


def words(text) -> str:
    return " ".join(str(text).split()).casefold()


def _newer(source_time, present) -> bool:
    try:
        return datetime.fromisoformat(source_time) > datetime.fromisoformat(present["updated_at"])
    except (KeyError, TypeError, ValueError):
        return False


def _key(field, name) -> str:
    """Removed subjects are kept as hashes: there is no text to show or forget."""
    return hashlib.sha256(f"{field}:{words(name)}".encode()).hexdigest()[:24]


def revision(state, field, name) -> int:
    """How often this entry was changed; kept by hash, so it survives a removal without its text."""
    return state.get("entry_revisions", {}).get(_key(field, name), 0)


def bump(state, field, name, at_least=0):
    number = max(revision(state, field, name), at_least) + 1
    state.setdefault("entry_revisions", {})[_key(field, name)] = number


def was_removed(state, field, name) -> bool:
    return _key(field, name) in state.get("removed", {})


def forbid(state, field, name, basis):
    """What he removed does not come back by itself; "" (no source) is always refused."""
    bases = state.setdefault("removed", {}).setdefault(_key(field, name), [""])
    if basis not in bases:
        bases.append(basis)


def allow(state, field, name):
    state.get("removed", {}).pop(_key(field, name), None)


def date(state, field, value, by, reason="", why="", basis=""):
    """When an interest or dislike was added, by whom, why and what it rests on."""
    extra = {"owner_reason": reason, "why": why, "basis": basis}
    row = {"at": datetime.now().isoformat(), "by": by, **{k: v for k, v in extra.items() if v}}
    state.setdefault("added", {}).setdefault(field, {})[value] = row


def explain(state, field, value, why, basis):
    """A listed entry is named again: what is new is kept, a second reason beside the first."""
    row = state.get("added", {}).get(field, {}).get(value, {})
    if row.get("by") == OWNER or not (why or basis):
        return
    if basis:
        row.setdefault("basis", basis)
    if why and row.setdefault("why", why) != why and why not in row.get("also", []):
        row["also"] = [*row.get("also", []), why][-MAX_ALSO:]
    state.setdefault("added", {}).setdefault(field, {})[value] = row


def provenance_of(state, field, value) -> dict:
    """An entry from before these were kept reads "unknown"."""
    row = state.get("added", {}).get(field, {}).get(value, {})
    who = {OWNER: "set by you", "her": "hers"}.get(row.get("by"), "unknown")
    why = "; ".join(filter(None, [row.get("why"), *row.get("also", [])]))
    return {"at": row.get("at"), "who": who, "why": why or row.get("owner_reason") or "unknown",
            "basis": row.get("basis") or "unknown"}


def undate(state, field, value):
    state.get("added", {}).get(field, {}).pop(value, None)


def replace(state, topic, row):
    """Put `row` in force; what it replaces goes to the subject's history."""
    old = state["opinions"].get(topic)
    if old:
        remember(state, topic, old)
    state["opinions"][topic] = row
    bump(state, "opinion", topic)


def remember(state, topic, old):
    past = state.setdefault("history", {}).setdefault(topic, [])
    past.append(dict(old, ended_at=datetime.now().isoformat()))
    del past[:-MAX_HISTORY]


def drop_waiting(state, keep):
    state["waiting"] = [row for row in state.get("waiting", []) if keep(row)]
    if not state["waiting"]:
        del state["waiting"]


def _refresh(present, row):
    """The same opinion again: her own record gains what is new, his stays as he left it."""
    if present.get("by") == OWNER:
        return
    new = {key: row[key] for key in ("reasoning", "basis") if row[key]}
    if row["kind"] != "unsure":
        new["kind"] = row["kind"]
    if any(present.get(key) != value for key, value in new.items()):
        present.update(new, updated_at=row["updated_at"])
        if local_mark.stamp():
            present[local_mark.FIELD] = True


def _wait(state, topic, row, present) -> str:
    waiting = state.get("waiting", [])
    if any(w["topic"] == topic and words(w["opinion"]) == words(row["opinion"]) for w in waiting):
        return f"That change to '{topic}' is already waiting for the owner."
    if len(waiting) >= MAX_WAITING:
        return f"Nothing was kept: {MAX_WAITING} changes are already waiting for the owner."
    entry = dict(row, topic=topic, id=secrets.token_hex(3))
    state["waiting"] = [*waiting, local_mark.mark(entry, present)]
    if present is None:
        return f"The owner removed your opinion on '{topic}'. This one waits for him."
    return (f"You already hold a different opinion on '{topic}', so it stays. "
            "The new one waits for the owner.")


def write(state, topic, row, source_time) -> str:
    """Her write; returns what happened to it."""
    present = state["opinions"].get(topic)
    recorded = f"Recorded opinion on '{topic}'."
    if present is None and was_removed(state, "opinion", topic):
        if row["basis"] in state["removed"][_key("opinion", topic)]:
            return f"Nothing was kept: the owner removed your opinion on '{topic}'."
        return _wait(state, topic, row, present)
    if present is None:
        state["opinions"][topic] = local_mark.mark(row)
    elif words(present.get("opinion")) == words(row["opinion"]):
        _refresh(present, row)
    elif present.get("by") != OWNER and row["reasoning"].strip() and _newer(source_time, present):
        replace(state, topic, local_mark.mark(row, present))
    else:
        return _wait(state, topic, row, present)
    return recorded


def erase(state, quoted):
    """Forgetting: every opinion, waiting change and past one that quotes the erased words."""
    def holds(topic, row):
        return any(map(quoted, (topic, row.get("opinion"), row.get("reasoning"),
                                row.get("owner_reason"), row.get("ended_why"))))

    for topic in [t for t, row in state["opinions"].items() if holds(t, row)]:
        del state["opinions"][topic]
    if "waiting" in state:
        drop_waiting(state, lambda row: not holds(row["topic"], row))
    for topic, past in list(state.get("history", {}).items()):
        past[:] = [row for row in past if not holds(topic, row)]
        if not past:
            del state["history"][topic]
    goals = state.get("goals", [])  # her older goal list
    goals[:] = [row for row in goals if not quoted(row.get("goal") if isinstance(row, dict) else row)]
    for field in ("interests", "dislikes"):
        marks = state.get(local_mark.FIELD, {}).get(field, [])
        for value in filter(quoted, state[field]):
            undate(state, field, value)
        _erase_reasons(state.get("added", {}).get(field, {}), quoted)
        state[field][:] = [value for value in state[field] if not quoted(value)]
        marks[:] = [value for value in marks if not quoted(value)]


def _erase_reasons(rows, quoted):
    for row in rows.values():
        for key in ("why", "owner_reason"):
            if quoted(row.get(key)):
                del row[key]
        if "also" in row:
            row["also"] = [why for why in row["also"] if not quoted(why)]
