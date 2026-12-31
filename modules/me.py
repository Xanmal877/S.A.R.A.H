"""`sarah_ctl.py me`: who she is and who the owner is to her, on one page (SOUL-09).

Only his own profile is read: other people's records are not part of this page."""
from modules.memory import local_mark
from modules.soul.identity_state import notes, opinions as rules
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, get_identity_state
from modules.soul.mental_state import owner as mood_owner
from modules.soul.person_profiles import changes, get_person_profile_store, waiting

LAST = 30


def _since(stamp) -> str:
    return str(stamp or "unknown")[:19]


def _entry(what, value, set_by, why, since, source="", marked=None) -> str:
    see = f"; source {source}" if source else ""
    return f"  {what}: {value}  [{set_by}; why: {why}; since {_since(since)}{see}]{local_mark.label(marked or {})}"


def _interests(state, field) -> list:
    lines = []
    for value in state[f"{field}s"]:
        known = rules.provenance_of(state, f"{field}s", value)
        marked = {local_mark.FIELD: value in state.get(local_mark.FIELD, {}).get(f"{field}s", [])}
        lines.append(_entry(field, value, known["who"], known["why"], known["at"],
                            f"{field}:{value}" if known["basis"] != "unknown" else "", marked))
    return lines


def _opinions(state) -> list:
    return [_entry(f"opinion on {topic}", row.get("opinion"),
                   "set by you" if row.get("by") == rules.OWNER else "hers",
                   row.get("owner_reason") or row.get("reasoning") or changes.NOT_RECORDED,
                   row.get("updated_at"), f"opinion:{topic}" if row.get("basis") else "", row)
            for topic, row in state["opinions"].items()]


def _notes(state) -> list:
    return [_entry(f"note {number}", row.get("note"), "set by you" if row.get("by") == rules.OWNER else "hers",
                   row.get("owner_reason") or changes.NOT_RECORDED, row.get("timestamp"), marked=row)
            for number, row in notes.with_ids(state["relationship_notes"])]


def _set_by(record) -> str:
    who = changes.who(record)
    return {"you": "set by you", "you, in a talk": "set by you in a talk",
            "your account": "from your account"}.get(who, "guessed")


def _his(profile) -> list:
    ids = {(row["section"], row["key"]): row["id"] for row in profile.get("changes", []) if row.get("event")}
    lines = []
    for (section, key), record in changes.values(profile).items():
        value = str(record.get("value"))
        if record.get("unsure"):
            value += f" (unsure: {changes.guesses(record)})"
        lines.append(_entry(waiting.label(section, key), value, _set_by(record), changes.why(record, to_owner=True),
                            record.get("recorded_at"), ids.get((section, key), ""), record))
    lines += [f"  waiting {row['id']}, {waiting.label(row['section'], row['key'])}: {row.get('value')}"
              f"{local_mark.label(row)}" for row in profile.get("waiting", [])]
    return lines


def _profile(character) -> dict:
    return get_person_profile_store(character).get_profile(OWNER_PERSON_ID) or {}


def page(character) -> list:
    state = get_identity_state(character).to_dict()
    hers = _interests(state, "interest") + _interests(state, "dislike") + _opinions(state)
    return ["Who she is", "Now:", *(f"  {line}" for line in mood_owner.view(character)),
            "Interests, dislikes and opinions:", *(hers or ["  none yet"]),
            "Who you are to her",
            *(_his(_profile(character)) + _notes(state) or ["  nothing is kept yet"])]


def _opinion_changes(state) -> list:
    found = []
    for topic in {*state.get("history", {}), *state["opinions"]}:
        rows = [*state.get("history", {}).get(topic, [])]
        present = state["opinions"].get(topic)
        rows += [present] if present else []
        for old, new in zip([None, *rows], rows):
            found.append((new.get("updated_at"), f"opinion on {topic}: {old and old.get('opinion')} -> "
                          f"{new.get('opinion')}", "you" if new.get("by") == rules.OWNER else "her",
                          new.get("owner_reason") or new.get("reasoning") or changes.NOT_RECORDED,
                          f"opinion:{topic}" if present is new and new.get("basis") else ""))
        if rows and not present and rows[-1].get("ended_why"):
            found.append((rows[-1].get("ended_at"), f"opinion on {topic}: {rows[-1].get('opinion')} -> None",
                          "you", rows[-1]["ended_why"], ""))
    return found


def _listed_changes(state) -> list:
    found = []
    for field in ("interests", "dislikes"):
        for value in state[field]:
            known = rules.provenance_of(state, field, value)
            if known["at"]:
                found.append((known["at"], f"{field[:-1]} added: {value}", known["who"], known["why"],
                              f"{field[:-1]}:{value}" if known["basis"] != "unknown" else ""))
    return found


def _note_changes(state) -> list:
    found = []
    for number, past in state.get("note_history", {}).items():
        present = notes.find(state, number)
        for old, new in zip(past, [*past[1:], present]):
            after = None if old.get("ended_why") or new is None else new.get("note")
            why = old.get("ended_why") or (new or {}).get("owner_reason") or changes.NOT_RECORDED
            found.append((old.get("ended_at"), f"note {number}: {old.get('note')} -> {after}", "you", why, ""))
    return found


def _profile_changes(profile) -> list:
    return [(row["at"], f"{waiting.label(row['section'], row['key'])}: {row['old']} -> {row['new']}",
             row["who"], row["why"], row["id"] if row.get("event") else "")
            for row in profile.get("changes", [])]


def recent(character) -> list:
    state = get_identity_state(character).to_dict()
    found = (_profile_changes(_profile(character)) + _opinion_changes(state) + _listed_changes(state)
             + _note_changes(state))
    found.sort(key=lambda row: str(row[0] or ""), reverse=True)
    return [f"{_since(at)}  {what}  [by {who}; why: {why}{f'; source {source}' if source else ''}]"
            for at, what, who, why, source in found[:LAST]] or ["No changes recorded yet."]
