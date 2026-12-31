"""The owner's own entry or removal of a preference, name or boundary (SOUL-09, SOUL-13).

Only the command line and the panel call this. It is in force at once and recorded as his."""
from datetime import datetime

from modules import audit_log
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


def set_entry(store, person, what, key, value, reason="", expect=None) -> tuple:
    """(done, sentence)."""
    value = value.strip()
    try:
        section, key = _address(what, key)
        if not (value and person.strip()):
            raise _Refused("Give the person and the value. Nothing was changed.")
        with store._edit(person.strip()) as profile:
            _check_seen(profile, section, key, value, expect)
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
    except _Refused as e:
        return False, str(e)
    audit_log.note("profile.changed", what, "set", "operator")
    return True, "Set. It is in force now."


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


def unset_entry(store, person, what, key="", reason="", expect=None) -> tuple:
    try:
        section, key = _address(what, key)
        with edit_json(store.storage_path, {"version": store._version, "people": {}}) as state:
            profile = state["people"].get(person)
            if profile is None:
                raise _Refused(f"No profile for {person}. Nothing was changed.")
            _check_seen(profile, section, key, None, expect)
            before = changes.values(profile)
            if not _take_away(profile, section, key):
                raise _Refused("Nothing of that name is kept. Nothing was changed.")
            changes.record(profile, before, removal=_record(None, reason, "profiles unset"))
    except _Refused as e:
        return False, str(e)
    audit_log.note("profile.changed", what, "removed", "operator")
    return True, "Removed."
