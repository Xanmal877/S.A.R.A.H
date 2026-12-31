"""A model's change to a preference or consent boundary (SOUL-13).

What the person or the operator stated stays, and a different value waits for the owner. A
consent boundary only becomes stricter by itself, and a first permission is no exception. What the person says in this talk replaces
at once. Whatever is replaced is kept as history.

The functions take one profile inside a locked edit."""
from datetime import datetime
import secrets

from modules.memory import local_mark
from modules.soul.identity_state import opinions as rules

SECTIONS = {"preferences": "preference", "consent_boundaries": "consent boundary"}
# Only an exact refusal is known to be the stricter value; anything else cannot be judged.
REFUSALS = frozenset(("no", "never", "none", "declined", "refused", "denied", "forbidden",
                      "not allowed", "do not", "don't", "no consent"))


def _refusal(value) -> bool:
    return rules.words(value).strip(" .!") in REFUSALS


def _protected(present) -> bool:
    return (present.get("by") == rules.OWNER or present.get("source_kind") == "user_stated"
            or str(present.get("source", "")).startswith("operator"))


def _may_replace(section, present, value, said) -> bool:
    if said:
        return True
    if section == "consent_boundaries":
        return _refusal(value) and not _refusal(present.get("value"))
    return not _protected(present)


def replace(profile, section, key, record):
    present = profile[section].get(key)
    if present:
        past = profile.setdefault("history", {}).setdefault(f"{section}:{key}", [])
        past.append(dict(present, ended_at=datetime.now().isoformat()))
        del past[:-rules.MAX_HISTORY]
    profile[section][key] = record


def write(profile, section, key, record, said) -> str:
    """"" when the value is in force, else what happened to it."""
    present = profile[section].get(key)
    if present is None:
        if section == "consent_boundaries" and not said and not _refusal(record["value"]):
            return _wait(profile, section, key, local_mark.mark(record))
        profile[section][key] = local_mark.mark(record)
    elif rules.words(present.get("value")) == rules.words(record["value"]):
        if said or not _protected(present):
            profile[section][key] = local_mark.mark(record, present)
    elif _may_replace(section, present, record["value"], said):
        replace(profile, section, key, local_mark.mark(record, present))
    else:
        return _wait(profile, section, key, local_mark.mark(record, present))
    return ""


def _wait(profile, section, key, record) -> str:
    waiting = profile.get("waiting", [])
    what = f"the {SECTIONS[section]} '{key}'"
    if any(w["section"] == section and w["key"] == key
           and rules.words(w["value"]) == rules.words(record["value"]) for w in waiting):
        return f"That change to {what} is already waiting for the owner."
    if len(waiting) >= rules.MAX_WAITING:
        return f"Nothing was kept: {rules.MAX_WAITING} changes are already waiting for the owner."
    profile["waiting"] = [*waiting, dict(record, section=section, key=key, id=secrets.token_hex(3))]
    if key not in profile[section]:
        return f"Nothing is allowed yet for {what}: the value waits for the owner."
    return f"The present value of {what} stays. The new one waits for the owner."


def not_yet(profile) -> dict:
    """Boundaries with nothing in force. She sees what waits, so a stated limit is known at once."""
    rows = profile.get("waiting")
    return {row["key"]: {**row, "value": f"nothing allowed yet; waits for the owner: {row.get('value')}"}
            for row in (rows if isinstance(rows, list) else [])
            if isinstance(row, dict) and row.get("section") == "consent_boundaries" and row.get("key")}


def decide(profile, action, number) -> bool:
    """Accept or decline one waiting change; False when this profile does not have it."""
    row = next((w for w in profile.get("waiting", []) if w["id"] == number), None)
    if row is None:
        return False
    profile["waiting"] = [w for w in profile["waiting"] if w["id"] != number]
    if action == "accept":
        record = {k: v for k, v in row.items() if k not in ("section", "key", "id")}
        record.update(by=rules.OWNER, recorded_at=datetime.now().isoformat())
        replace(profile, row["section"], row["key"], record)
    return True


def _drop_damaged(profile):
    """Fields of a wrong type cannot be searched; what cannot be read is not kept."""
    profile["preferences"] = {k: v for k, v in profile["preferences"].items() if isinstance(v, dict)}
    if "waiting" in profile:
        rows = profile["waiting"] if isinstance(profile["waiting"], list) else []
        profile["waiting"] = [w for w in rows if isinstance(w, dict) and {"section", "key", "id"} <= set(w)]
    if "history" in profile:
        past = profile["history"] if isinstance(profile["history"], dict) else {}
        profile["history"] = {name: [r for r in rows if isinstance(r, dict)]
                              for name, rows in past.items() if isinstance(rows, list)}


def erase(profile, quoted):
    """Forgetting: values that quote the erased words. A boundary in force stays: without it she
    would be allowed more than before."""
    _drop_damaged(profile)

    def holds(key, row):
        return quoted(key) or quoted(row.get("value"))

    for key, row in list(profile["preferences"].items()):
        if holds(key, row):
            del profile["preferences"][key]
    if "waiting" in profile:
        profile["waiting"] = [w for w in profile["waiting"] if not holds(w["key"], w)]
    for name, past in list(profile.get("history", {}).items()):
        past[:] = [row for row in past if not holds(name, row)]
        if not past:
            del profile["history"][name]
