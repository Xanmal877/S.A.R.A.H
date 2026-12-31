"""Every change of a name, preference or boundary: old, new, when, who, why and its event (SOUL-09).

The rows are written inside the same locked edit as the value they describe."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import json
import secrets

from modules.memory import episode_source, local_mark
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.identity_state import opinions as opinion_rules
from modules.soul.person_profiles import waiting

LIMIT = 200
MAX_WHY = 200
NOT_RECORDED = "not recorded"
IN_TALK = "he said so in a talk"
# The approved proposal being run now; only `sarah_ctl run` sets it.
_proposal: ContextVar = ContextVar("profile_change_proposal", default=None)


def _proposal_passage(entry) -> str:
    return json.dumps({"tool": entry.get("tool"), "args": entry.get("args")}, sort_keys=True,
                      ensure_ascii=False, default=str)


@contextmanager
def from_proposal(entry):
    token = _proposal.set(entry)
    try:
        yield
    finally:
        _proposal.reset(token)


def _event(kind, ref, passage_sha) -> dict:
    return {"kind": kind, "ref": ref, "sha256": passage_sha}


def command_event(command: str) -> dict:
    return _event("command", command, episode_source.digest(command))


def current_event():
    entry = _proposal.get()
    if entry is not None:
        return _event("proposal", entry["id"], episode_source.digest(_proposal_passage(entry)))
    found = episode_source.current()
    return _event(*found) if found else None


def told(why="", event=None) -> dict:
    """What a new record carries about where it came from; empty parts are left out."""
    why = " ".join(str(why or "").split())[:MAX_WHY]
    event = event or current_event()
    return {**({"why": why} if why else {}), **({"event": event} if event else {})}


def _owners(record) -> bool:
    return record.get("by") == "owner" or str(record.get("source", "")).startswith("operator")


def who(record) -> str:
    if _owners(record):
        return "you"
    if record.get("source_kind") == "user_stated":
        return "you, in a talk"
    return "your account" if record.get("source") == waiting.ACCOUNT else "her"


def why(record, to_owner=False) -> str:
    """`to_owner`: the record is about the one who reads it."""
    given = record.get("why")
    if _owners(record):
        return given or NOT_RECORDED
    if record.get("source_kind") == "user_stated":
        return "you said so in a talk" if to_owner else IN_TALK
    return f"her reason: {given}" if given else NOT_RECORDED


def guesses(record) -> str:
    """"she guessed tea, then coffee"."""
    return f"she guessed {', then '.join(map(str, [*record.get('rivals', []), record.get('value')]))}"


def values(profile) -> dict:
    """A copy of what is in force, by (section, key)."""
    held = {(section, key): dict(row) for section in ("preferences", "consent_boundaries")
            for key, row in profile.get(section, {}).items() if isinstance(row, dict)}
    name = waiting.named(profile)
    if name:
        held[waiting.NAME] = dict(name)
    return held


def revision(profile, section, key) -> int:
    """0 for an entry never changed since these numbers, and for one that never was."""
    record = values(profile).get((section, key))
    if record is not None:
        return record.get("revision", 0)
    return next((row.get("revision", 0) for row in reversed(profile.get("changes", []))
                 if (row["section"], row["key"]) == (section, key)), 0)


def _stored(profile, section, key):
    if section == waiting.NAME[0]:
        rows = profile.get(section)
        return rows.get(key) if isinstance(rows, dict) else None
    return profile.get(section, {}).get(key)


def _row(section, key, old, new, after) -> dict:
    record = new if new is not None else after
    row = {"id": secrets.token_hex(4), "section": section, "key": key,
           "old": old.get("value") if old else None, "new": new.get("value") if new else None,
           "at": datetime.now().isoformat(), "who": who(record), "why": why(record)}
    if record.get("event"):
        row["event"] = record["event"]
    if (old or {}).get(local_mark.FIELD) or record.get(local_mark.FIELD):
        row[local_mark.FIELD] = True
    return row


def record(profile, before, removal=None):
    """Log what differs from `before`. `removal`: the record describing who took an entry away."""
    after = values(profile)
    for name in [*before, *(n for n in after if n not in before)]:
        old, new = before.get(name), after.get(name)
        settled = old and new and old.get("unsure") and not new.get("unsure")
        if old and new and str(old.get("value")) == str(new.get("value")) and not settled:
            _keep_number(profile, name, old)
            continue
        number = old.get("revision", 0) + 1 if old else _after_removal(profile, name)
        stored = _stored(profile, *name)
        if stored is not None and number:
            stored["revision"] = number
        row = _row(*name, old, new, removal or new or {})
        if number:
            row["revision"] = number
        profile["changes"] = [*profile.get("changes", []), row][-LIMIT:]


def _keep_number(profile, name, old):
    stored = _stored(profile, *name)
    if stored is not None and old.get("revision"):
        stored["revision"] = old["revision"]


def _after_removal(profile, name) -> int:
    past = [row for row in profile.get("changes", []) if (row["section"], row["key"]) == name]
    return past[-1].get("revision", 0) + 1 if past else 0


def removed(profile, section, key, value) -> bool:
    """Whether the last thing that happened to this entry is that the owner took this value away."""
    last = next((row for row in reversed(profile.get("changes", []))
                 if (row["section"], row["key"]) == (section, key)), None)
    return (section != "consent_boundaries" and last is not None and last.get("new") is None
            and last.get("who") == "you" and opinion_rules.words(last.get("old")) == opinion_rules.words(value))


def find(people, number):
    """(person id, change row) for a change id, or None."""
    return next(((person, row) for person, profile in people.items()
                 for row in profile.get("changes", []) if row.get("id") == number), None)


def erase(profile, quoted):
    """Forgetting: rows and reasons that quote the erased words."""
    def holds(row):
        return any(row.get(part) is not None and quoted(str(row[part])) for part in ("key", "old", "new", "why"))

    if "changes" in profile:
        profile["changes"] = [row for row in profile["changes"] if isinstance(row, dict) and not holds(row)]


def _stored_record(character, basis):
    """An "episode:7" or "fact:12" that an interest, dislike or opinion rests on."""
    name, _, number = str(basis).partition(":")
    source = opinion_rules.SOURCES.get(name)
    record = source(character, int(number)) if source and number.isdigit() else None
    return name, number, record


def resolve_identity(character, state, ref):
    """For "opinion:TOPIC", "interest:VALUE" or "dislike:VALUE": as `resolve`, plus the record's mark."""
    field, _, name = ref.partition(":")
    if field == "opinion":
        row = state["opinions"].get(name)
    else:
        rows = state.get(f"{field}s", []) if field in ("interest", "dislike") else []
        row = state.get("added", {}).get(f"{field}s", {}).get(name, {}) if name in rows else None
    if row is None:
        return None, None, f"No {field} '{name}'.", {}
    kind, number, record = _stored_record(character, row.get("basis"))
    if record is None:
        return None, None, episode_source.GONE if number else f"No source was kept: {NOT_RECORDED}.", {}
    if kind == "fact":
        return f"fact {number}", str(record.get("value")), "", record
    where, text, refused = f"memory #{number}", str(record.get("content")), ""
    origin, passage, _ = resolve(character, {"kind": record.get("origin_kind"), "ref": record.get("origin_ref"),
                                             "sha256": record.get("origin_sha256")}
                                 if record.get("origin_kind") else None)
    if origin:
        where, text = f"{where}, from {origin}", "\n".join(filter(None, (text, passage)))
    return where, text, refused, record


def resolve(character, event):
    """(where it came from, passage, "") or (None, None, why not), as `episodes source` does."""
    if not event:
        return None, None, f"No source was kept: {NOT_RECORDED}."
    kind, ref = event.get("kind"), event.get("ref")
    if kind == "command":
        return f"your command: sarah_ctl.py {ref}", "", ""
    if kind == "proposal":
        entry = get_action_proposal_store(character).get(ref)
        text = None if entry is None else _proposal_passage(entry)
        if text is None:
            return None, None, episode_source.GONE
        if episode_source.digest(text) != event.get("sha256"):
            return None, None, episode_source.CHANGED
        return f"action proposal {ref}", text, ""
    episode = {"origin_kind": kind, "origin_ref": ref, "origin_sha256": event.get("sha256")}
    text, refused = episode_source.passage(character, episode)
    if text is None:
        return None, None, refused
    return episode_source.where(episode), text, ""
