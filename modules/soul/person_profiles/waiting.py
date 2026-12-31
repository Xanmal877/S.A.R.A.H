"""A model's change to a preference or consent boundary (SOUL-13).

What the person or the operator stated stays, and a different value waits for the owner. A
consent boundary only becomes stricter by itself, and a first permission is no exception. What the person says in this talk replaces
at once. Whatever is replaced is kept as history.

The functions take one profile inside a locked edit."""
from datetime import datetime
import re
import secrets

from modules.memory import local_mark
from modules.soul.identity_state import opinions as rules

SECTIONS = {"preferences": "preference", "consent_boundaries": "consent boundary", "name": "display name"}
ACCOUNT = "discord-author"  # what discord/main.py writes
NAME = ("name", "display_name")  # the display name is kept like a preference, under this section and key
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


def _number_of(one, other) -> bool:
    """The same word, singular or plural. Strict: a match lets a permission replace a refusal."""
    short, long = sorted((one, other), key=len)
    return (long in (short, short + "s") or (long == short + "es" and short.endswith(("s", "x", "z", "ch", "sh", "o")))
            or (short.endswith("y") and long == short[:-1] + "ies"))


def same_name(one, other) -> bool:
    """One boundary under two names: the same words, whatever their case, plural or order."""
    first, second = (set(re.findall(r"[^\W_]+", str(key).casefold())) - {"s"}  # of "bob's"
                     for key in (one, other))
    if one == other or not (first and second):
        return one == other
    return all(any(_number_of(word, match) for match in b) for a, b in ((first, second), (second, first))
               for word in a)


def same_boundary(rows, key) -> list:
    """The names in `rows` that are this boundary."""
    return [other for other in rows if same_name(other, key)]


def refused_as(rows, key):
    """The name under which this boundary is refused, or None."""
    return next((other for other in same_boundary(rows, key)
                 if isinstance(rows[other], dict) and _refusal(rows[other].get("value"))), None)


def _held_as(rows, key) -> str:
    """Where a write goes: a refusal first, then this name, then another name of it."""
    names = same_boundary(rows, key)
    return refused_as(rows, key) or (key if key in rows or not names else names[0])


def in_force(rows) -> dict:
    """Without what is permitted under one name and refused under another."""
    return {key: row for key, row in rows.items() if refused_as(rows, key) is None or _refusal(row.get("value"))}


def label(section, key) -> str:
    return SECTIONS[section] if section == NAME[0] else f"{SECTIONS[section]} {key}"


def named(profile):
    """The record of the display name now, or None without a name. A name from before records
    counts as stated when anything in this profile was, so that a guess waits."""
    name = profile.get("display_name")
    if not name:
        return None
    rows = profile.get(NAME[0])
    record = rows.get(NAME[1]) if isinstance(rows, dict) else None
    if isinstance(record, dict) and record.get("value") == name:
        return record
    known = next((row for row in reversed(profile.get("provenance", [])) if _protected(row)), {})
    record = {k: known[k] for k in ("source", "source_kind", "confidence", "recorded_at") if k in known}
    record["value"] = name
    if profile.get("name_local_only"):
        record[local_mark.FIELD] = True
    return record


def _load_name(profile):
    present = named(profile)
    profile[NAME[0]] = {NAME[1]: present} if present else {}


def show_name(profile):
    """Make `display_name` follow its record."""
    record = profile.get(NAME[0], {}).get(NAME[1])
    if record:
        profile["display_name"] = record["value"]
        profile["name_local_only"] = bool(record.get(local_mark.FIELD))
    else:
        profile.pop(NAME[0], None)


def set_name(profile, record):
    """A write by the runtime or the operator. The same name again keeps the stronger record, and
    an account's name never replaces the one the person gave."""
    _load_name(profile)
    present = profile[NAME[0]].get(NAME[1])
    if present and record["source"] == ACCOUNT and _protected(present):
        return
    if not present or rules.words(present["value"]) != rules.words(record["value"]):
        replace(profile, *NAME, record)
    elif _protected(record) or not _protected(present):
        doubt(present, record)
        profile[NAME[0]][NAME[1]] = record
    show_name(profile)


MAX_RIVALS = 5


def doubt(present, record):
    """One guess that contradicts another: the newer is used, both stay visible until he says."""
    if present is None or _protected(present) or _protected(record):
        return
    old, new = present.get("value"), record["value"]
    if rules.words(old) != rules.words(new):
        record["rivals"] = [*present.get("rivals", []), old][-MAX_RIVALS:]
        record["unsure"] = True
    elif present.get("unsure"):
        record.update(rivals=present.get("rivals", []), unsure=True)


def replace(profile, section, key, record):
    if section == NAME[0]:
        _load_name(profile)
    present = profile[section].get(key)
    others = [k for k in same_boundary(profile[section], key) if k != key] if section == "consent_boundaries" else []
    if present or others:
        past = profile.setdefault("history", {}).setdefault(f"{section}:{key}", [])
        ended = [present] if present else []
        ended += [profile[section].pop(other) for other in others]
        past.extend(dict(row, ended_at=datetime.now().isoformat()) for row in ended)
        del past[:-rules.MAX_HISTORY]
    if section != "consent_boundaries":
        doubt(present, record)
    profile[section][key] = record


def write(profile, section, key, record, said) -> str:
    """"" when the value is in force, else what happened to it."""
    if section == NAME[0]:
        _load_name(profile)
    elif section == "consent_boundaries":
        key = _held_as(profile[section], key)
    present = profile[section].get(key)
    if present is None:
        if section == "consent_boundaries" and not said and not _refusal(record["value"]):
            return _wait(profile, section, key, local_mark.mark(record))
        profile[section][key] = local_mark.mark(record)
    elif rules.words(present.get("value")) == rules.words(record["value"]):
        if said or not _protected(present):
            record = local_mark.mark(record, present)
            if section != "consent_boundaries":
                doubt(present, record)
            profile[section][key] = record
    elif _may_replace(section, present, record["value"], said):
        replace(profile, section, key, local_mark.mark(record, present))
    else:
        return _wait(profile, section, key, local_mark.mark(record, present))
    return ""


def _wait(profile, section, key, record) -> str:
    waiting = profile.get("waiting", [])
    what = "the display name" if section == NAME[0] else f"the {SECTIONS[section]} '{key}'"
    if any(w["section"] == section
           and (w["key"] == key or (section == "consent_boundaries" and same_name(w["key"], key)))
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
        hers = f"; her reason: {record['why']}" if record.get("why") else ""
        record.update(by=rules.OWNER, recorded_at=datetime.now().isoformat(), why=f"you accepted it{hers}")
        replace(profile, row["section"], row["key"], record)
        if row["section"] == NAME[0]:
            show_name(profile)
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


def _erase_about(row, quoted):
    """A reason or an earlier guess that quotes the erased words goes; the value is judged apart."""
    if quoted(row.get("why")):
        del row["why"]
    if any(map(quoted, row.get("rivals", []))):
        row["rivals"] = [value for value in row["rivals"] if not quoted(value)]


def erase(profile, quoted):
    """Forgetting: values that quote the erased words. A boundary in force stays: without it she
    would be allowed more than before."""
    _drop_damaged(profile)

    def holds(key, row):
        return quoted(key) or quoted(row.get("value"))

    rows = [*profile["preferences"].values(), *profile.get("consent_boundaries", {}).values(),
            *profile.get("waiting", []), *(r for past in profile.get("history", {}).values() for r in past)]
    for row in (row for row in rows if isinstance(row, dict)):
        _erase_about(row, quoted)
    for key, row in list(profile["preferences"].items()):
        if holds(key, row):
            del profile["preferences"][key]
    if "waiting" in profile:
        profile["waiting"] = [w for w in profile["waiting"] if not holds(w["key"], w)]
    for name, past in list(profile.get("history", {}).items()):
        past[:] = [row for row in past if not holds(name, row)]
        if not past:
            del profile["history"][name]
