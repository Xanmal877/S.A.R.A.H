"""The owner's own entry or removal of a preference, name or boundary (SOUL-09, SOUL-13).

Only the command line and the panel call this. It is in force at once and recorded as his."""
from datetime import datetime

from modules import audit_log, edits
from modules.memory import local_mark
from modules.memory.json_file_store import edit_json
from modules.soul.identity_state import opinions as rules
from modules.soul.person_profiles import changes, waiting

SECTIONS = {"preference": "preferences", "name": waiting.NAME[0], "boundary": "consent_boundaries"}


class _Refused(ValueError):
    """Raised inside the locked edit, so that nothing is saved."""


def _record(value, reason, command) -> dict:
    record = {"value": value, "source": "operator", "source_kind": "user_stated", "confidence": 1.0,
              "recorded_at": datetime.now().isoformat(), "by": rules.OWNER, "event": changes.command_event(command)}
    why = " ".join(str(reason).split())[:changes.MAX_WHY]
    return {**record, "why": why} if why else record


def _check_seen(profile, section, key, value, expect):
    now = changes.revision(profile, section, key)
    if expect is None or now == expect:
        return
    held = changes.values(profile).get((section, key), {}).get("value")
    seen = next((row["new"] for row in reversed(profile.get("changes", []))
                 if (row["section"], row["key"], row.get("revision", 0)) == (section, key, expect)), None)
    yours = "remove it" if value is None else f"'{value}'"
    raise _Refused(f"Changed since you saw it (you saw revision {expect}: '{seen}'). It is now revision {now}: "
                   f"'{held}'. Yours: {yours}. Nothing was changed.")


def _names(profile, section, key) -> list:
    """The entry, and for a boundary the same one under other names."""
    if section != "consent_boundaries":
        return [key]
    return waiting.same_boundary(profile.get(section, {}), key) or [key]


def _held(profile, section, key) -> tuple:
    """(revision, value, the record) of what is in force."""
    if section == waiting.NAME[0]:
        records = [changes.values(profile).get((section, key))]
    else:
        records = [changes.values(profile).get((section, name)) for name in _names(profile, section, key)]
    records = [record for record in records if record]
    value = "; ".join(str(record.get("value")) for record in records) or None
    return changes.revision(profile, section, key), value, (records[0] if records else {})


def noted(store, person, what, key) -> tuple:
    """What a command sees when it starts; None when the command cannot name an entry."""
    if what not in SECTIONS:
        return None
    key = waiting.NAME[1] if what == "name" else " ".join(key.split())
    return _held(store.get_profile(person.strip()) or {}, SECTIONS[what], key)[:2]


def _was(record) -> str:
    who = changes.who(record) if record else ""
    how = {"you": "set by you", "you, in a talk": "set by you in a talk",
           "your account": "from your account", "her": "guessed by her"}.get(who, "")
    return edits.replaced(record.get("value"), how, record.get("recorded_at"))


def _drop_answered(profile, section, key, value):
    """A waiting change that asks for what is now in force is answered."""
    if "waiting" in profile:
        profile["waiting"] = [row for row in profile["waiting"] if not (
            (row["section"], row["key"]) == (section, key) and rules.words(row["value"]) == rules.words(value))]


def _address(what, key):
    if what not in SECTIONS:
        raise _Refused("Say preference, name or boundary. Nothing was changed.")
    section, key = SECTIONS[what], waiting.NAME[1] if what == "name" else " ".join(key.split())
    if not key:
        raise _Refused("Give the key. Nothing was changed.")
    return section, key


def noted_waiting(store, number, person=None):
    """(person, row, what the waiting change would replace), or None."""
    for person_id, profile in store.to_dict()["people"].items():
        row = next((w for w in profile.get("waiting", []) if w["id"] == number), None)
        if row and person in (None, person_id):
            return person_id, row, _held(profile, row["section"], row["key"])[:2]
    return None


def check_waiting(profile, number, seen):
    """Under the store's lock: the entry an accepted change replaces is still the one noted."""
    row = next((w for w in profile.get("waiting", []) if w["id"] == number), None)
    if row and seen:
        edits.unchanged(seen, _held(profile, row["section"], row["key"])[:2], f"accept '{row.get('value')}'")


def set_entry(store, person, what, key, value, reason="", expect=None, seen=None) -> tuple:
    """(done, sentence)."""
    value = value.strip()
    try:
        section, key = _address(what, key)
        if not (value and person.strip()):
            raise _Refused("Give the person and the value. Nothing was changed.")
        with store._edit(person.strip()) as profile:
            _check_seen(profile, section, key, value, expect)
            *now, before = _held(profile, section, key)
            edits.unchanged(seen, tuple(now), f"'{value}'")
            old = changes.values(profile).get((section, key))
            record = local_mark.mark(_record(value, reason, "profiles set"), old)
            if section == waiting.NAME[0]:
                profile.setdefault(section, {})
            if old and str(old.get("value")) == value:
                (profile[section] if section != waiting.NAME[0] else profile.setdefault(section, {}))[key] = record
            else:
                waiting.replace(profile, section, key, record)
            if section == waiting.NAME[0]:
                waiting.show_name(profile)
            _drop_answered(profile, section, key, value)
    except (_Refused, edits.Changed) as e:
        return False, str(e)
    audit_log.note("profile.changed", what, "set", "operator")
    was = _was(before) if str(before.get("value")) != value else ""
    return True, f"Set.{was}" if was else "Set. It is in force now."


def _take_away(profile, section, key) -> bool:
    if section == waiting.NAME[0]:
        present = waiting.named(profile)
        names = [key] if present else []
        rows = {key: present}
    else:
        rows = profile[section]
        names = waiting.same_boundary(rows, key) if section == "consent_boundaries" else [k for k in rows if k == key]
    for name in names:
        past = profile.setdefault("history", {}).setdefault(f"{section}:{name}", [])
        past.append(dict(rows[name], ended_at=datetime.now().isoformat()))
        del past[:-rules.MAX_HISTORY]
        if section != waiting.NAME[0]:
            del rows[name]
    if section == waiting.NAME[0] and names:
        profile["display_name"] = ""
        profile.pop(section, None)
        profile.pop("name_local_only", None)
    return bool(names)


def unset_entry(store, person, what, key="", reason="", expect=None, seen=None) -> tuple:
    try:
        section, key = _address(what, key)
        with edit_json(store.storage_path, {"version": store._version, "people": {}}) as state:
            profile = state["people"].get(person)
            if profile is None:
                raise _Refused(f"No profile for {person}. Nothing was changed.")
            _check_seen(profile, section, key, None, expect)
            *now, held = _held(profile, section, key)
            edits.unchanged(seen, tuple(now), "remove it")
            before = changes.values(profile)
            if not _take_away(profile, section, key):
                raise _Refused("Nothing of that name is kept. Nothing was changed.")
            changes.record(profile, before, removal=_record(None, reason, "profiles unset"))
    except (_Refused, edits.Changed) as e:
        return False, str(e)
    audit_log.note("profile.changed", what, "removed", "operator")
    return True, f"Removed.{_was(held)}"
