"""Bounded, short-lived transcript of each caller's recent conversation."""
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import re
import time
from pathlib import Path

from modules.memory import local_mark
from modules.memory.json_file_store import _read_json, edit_json, state_dir
from modules.redaction import redact
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID

logger = logging.getLogger("Conversation")

MAX_TURNS = 20
MAX_AGE_S = 24 * 60 * 60
MAX_TEXT_CHARS = 2000
OPENING_MAX_AGE_S = 5 * 60
OPENING_MAX_CHARS = 280
OWNER_CLI = "owner_cli"
CUT_MARK = " … [cut] … "
_SIDE_FLOOR = 200
_private_opening_reply = ContextVar("private_opening_reply", default=False)
# Openings that take back something said before; matched on the caller's words only.
_CORRECTION = re.compile(
    r"^\W*(?:no\s*,|nein\s*,|actually\b|sorry\s*,|i mean\b|make that\b|scratch that\b|that(?:'s| is| was) wrong\b"
    r"|eigentlich\b)|\b(?:correction|i meant|korrektur|ich meinte)\b", re.IGNORECASE)


def _path(character_id):
    return Path(state_dir(character_id)) / "conversations.json"


def now():
    return time.time()


def _empty():
    return {"version": 1, "people": {}}


def _is_turn(turn):
    return (isinstance(turn, dict) and type(turn.get("at")) in (int, float)
            and isinstance(turn.get("user"), str) and isinstance(turn.get("reply"), str))


def _checked(data):
    for turns in data["people"].values():
        if not isinstance(turns, list) or not all(map(_is_turn, turns)):
            raise ValueError("Unsupported or malformed state file")
    if "checkpoints" in data:  # an offer to go on: a bad one is dropped, the talk stays
        rows = data["checkpoints"] if isinstance(data["checkpoints"], dict) else {}
        data["checkpoints"] = {person: row for person, row in rows.items() if _is_checkpoint(row)}
    return data


def _is_checkpoint(row) -> bool:
    return (isinstance(row, dict) and type(row.get("at")) in (int, float)
            and isinstance(row.get("asked"), str) and isinstance(row.get("next"), str)
            and isinstance(row.get("tools"), list))


def _fresh(turns, now):
    return [turn for turn in turns if now - turn["at"] < MAX_AGE_S]


def _prune(people, now):
    for person_id in list(people):
        people[person_id] = _fresh(people[person_id], now)[-MAX_TURNS:]
        if not people[person_id]:
            del people[person_id]


def _prune_checkpoints(data, now):
    """Where a cancelled talk was: one per person, gone after a day."""
    kept = {person: row for person, row in data.pop("checkpoints", {}).items() if now - row["at"] < MAX_AGE_S}
    if kept:
        data["checkpoints"] = kept


def owner_opening_granted(section):
    return (isinstance(section, dict) and section.get("enabled") is True
            and section.get("initiate_speech") is True and section.get("opening_reply") == OWNER_CLI)


def _discard_opening(data):
    data.pop("opening", None)
    data.pop("opening_attempt", None)


def begin_opening(character_id, attempt):
    """Reserve delivery; owner activity or a clear can invalidate it."""
    with edit_json(_path(character_id), _empty()) as data:
        _checked(data)["opening_attempt"] = attempt
        if not _fresh_opening(data.get("opening"), now()):
            data.pop("opening", None)


def opening_is_current(character_id, attempt):
    """Read the last atomic commit without taking the writer lock."""
    try:
        data = _checked(_read_json(_path(character_id), _empty()))
        return attempt is not None and data.get("opening_attempt") == attempt
    except (OSError, ValueError, RuntimeError) as exc:
        logger.warning("Could not check Sarah's opening: %s", type(exc).__name__)
        return False


def record_opening(character_id, attempt, words, *, local):
    """One completed opening, not a turn or evidence of a listener."""
    with edit_json(_path(character_id), _empty(), only_if_changed=True) as data:
        if _checked(data).get("opening_attempt") != attempt:
            return
        _discard_opening(data)
        data["opening"] = {"at": now(), "words": shortened(redact(words), OPENING_MAX_CHARS),
                           "local": local, "binding": OWNER_CLI, "person": OWNER_PERSON_ID}


def _fresh_opening(row, at):
    return (isinstance(row, dict) and row.get("binding") == OWNER_CLI and row.get("person") == OWNER_PERSON_ID
            and type(row.get("at")) in (int, float) and at - OPENING_MAX_AGE_S < row["at"] <= at
            and type(row.get("local")) is bool and isinstance(row.get("words"), str)
            and 0 < len(row["words"]) <= OPENING_MAX_CHARS and row["words"].isprintable())


def take_owner_cli_opening(character_id, person_id, *, model_route):
    """Withdraw pending delivery at CLI intake; take any eligible completed opening."""
    if character_id != "sarah" or person_id != OWNER_PERSON_ID or model_route not in ("local", "cloud"):
        return None
    try:
        path = _path(character_id)
        if not path.exists():
            return None
        with edit_json(path, _empty(), only_if_changed=True) as data:
            _checked(data).pop("opening_attempt", None)
            row = data.get("opening")
            if not _fresh_opening(row, now()):
                data.pop("opening", None)
            elif row["local"] is (model_route == "local"):
                del data["opening"]
                return row["words"]
    except (OSError, ValueError, RuntimeError) as exc:
        logger.warning("Could not read Sarah's opening: %s", type(exc).__name__)
    return None


def save_checkpoint(character_id, person_id, asked, tools, next_step, *, local=None):
    if character_id == 'sarah' and person_id == OWNER_PERSON_ID and _private_opening_reply.get():
        return
    with edit_json(_path(character_id), _empty()) as data:
        _checked(data)
        at = now()
        row = {"at": at, "asked": _stored_text(asked), "tools": sorted(set(tools)),
               "next": next_step, "local": local}
        data.setdefault("checkpoints", {})[person_id] = local_mark.mark(row)
        _prune_checkpoints(data, at)


def restore_checkpoint(character_id, person_id, row):
    """The request it was offered in got no answer: it was not offered."""
    with edit_json(_path(character_id), _empty()) as data:
        _checked(data).setdefault("checkpoints", {}).setdefault(person_id, row)


def take_checkpoint(character_id, person_id, *, local_model):
    """The person's checkpoint, once. One this model may not read stays for one that may."""
    path = _path(character_id)
    try:
        row = _read_json(path, _empty()).get("checkpoints", {}).get(person_id)
        if row is None or local_model is False and (row.get("local") is not False or row.get(local_mark.FIELD)):
            return None
        with edit_json(path, _empty()) as data:
            row = _checked(data).get("checkpoints", {}).pop(person_id, None)
            _prune_checkpoints(data, now())
        if row is None or now() - row["at"] >= MAX_AGE_S:
            return None
        local_mark.visible([row])
        return row
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        logger.warning("Could not read where the talk was: %s", type(e).__name__)
        return None


def shortened(text, limit):
    """The start and the end of a long text, with a mark where the middle was."""
    if len(text) <= limit:
        return text
    head = (limit - len(CUT_MARK)) * 2 // 3
    return text[:head] + CUT_MARK + text[head + len(CUT_MARK) - limit:]


def corrects(text) -> bool:
    return bool(_CORRECTION.search(text))


def indented(text):
    """As a prompt shows it: continuation lines cannot pose as another section or speaker."""
    return "\n  ".join(text.splitlines())


def ago(seconds):
    if seconds < 90:
        return "just now"
    count, unit = (int(seconds // 60), "minute") if seconds < 3600 else (int(seconds // 3600), "hour")
    return f"{count} {unit}{'' if count == 1 else 's'} ago"


def _stored_text(text):
    return shortened(redact(text), MAX_TEXT_CHARS)


@contextmanager
def private_opening_reply():
    """A reply could quote the private opening. Do not copy it into shared recall."""
    token = _private_opening_reply.set(True)
    try:
        yield
    finally:
        _private_opening_reply.reset(token)


def record_turn(character_id, person_id, user_text, reply, *, local=None):
    """`local`: whether a local model wrote the reply (None = unknown)."""
    with edit_json(_path(character_id), _empty()) as data:
        people = _checked(data)["people"]
        if person_id == OWNER_PERSON_ID:
            _discard_opening(data)
            if character_id == "sarah" and _private_opening_reply.get():
                return
        at = now()
        turn = {"at": at, "user": _stored_text(user_text), "reply": _stored_text(reply), "local": local}
        people.setdefault(person_id, []).append(local_mark.mark(turn))
        _prune(people, at)


def _cloud_turns(turns):
    """The turns a cloud model wrote. A correction it may not see also hides what it corrects."""
    kept = []
    for turn in turns:
        if turn.get("local") is False:
            kept.append(turn)
        elif _CORRECTION.search(turn["user"]):
            kept = []
    return kept


def _size(turn):
    return len(indented(turn["user"])) + len(indented(turn["reply"]))


def _short(turn, limit):
    sides = {key: turn[key] if len(indented(turn[key])) <= limit
             else shortened(" ".join(turn[key].splitlines()), limit) for key in ("user", "reply")}
    return {**turn, **sides}


def _shortened_to_fit(newest_first, max_chars):
    """Older long turns lose their middle; the newest keeps what they leave, at least half."""
    older = [_short(turn, max(_SIDE_FLOOR, max_chars // 10)) for turn in newest_first[1:]]
    room = max(max_chars // 2, max_chars - sum(map(_size, older)))
    return [_short(newest_first[0], max(_SIDE_FLOOR, room // 2)), *older]


def _within(newest_first, max_chars):
    """Whole turns, newest first; long ones are shortened only when they do not all fit."""
    if sum(map(_size, newest_first)) > max_chars:
        newest_first = _shortened_to_fit(newest_first, max_chars)
    picked = []
    for turn in newest_first:
        max_chars -= _size(turn)
        if max_chars < 0:
            break
        picked.append(turn)
    return picked


def recent_turns(character_id, person_id, limit=8, max_chars=4000, *, local_model=None):
    """Oldest first; the newest turns get the character budget. With
    local_model=False only turns a cloud model wrote are returned: a local
    model's replies may quote the screen, clipboard, files or logs."""
    path = _path(character_id)
    try:
        people = _checked(_read_json(path, _empty()))["people"]
    except (OSError, ValueError) as e:
        logger.warning("Could not load %s: %s", path, e)
        return []
    turns = people.get(person_id, [])
    if local_model is False:
        turns = _cloud_turns(turns)
    return _within(_fresh(turns, now())[::-1][:limit], max_chars)[::-1]


def erase_turns_where(character_id, doomed):
    """Erase every turn `doomed(turn)` picks; returns how many were removed."""
    path = _path(character_id)
    if not path.exists():
        return 0
    removed = 0
    with edit_json(path, _empty()) as data:
        people = _checked(data)["people"]
        row = data.get("opening")
        # A pending write cannot be checked against the words being forgotten yet.
        data.pop("opening_attempt", None)
        if not _fresh_opening(row, now()) or doomed({"user": "", "reply": row["words"]}):
            data.pop("opening", None)
        for person_id, row in list(data.get("checkpoints", {}).items()):
            if doomed({"user": row["asked"], "reply": ""}):
                del data["checkpoints"][person_id]
        for person_id, turns in list(people.items()):
            kept = [turn for turn in turns if not doomed(turn)]
            removed += len(turns) - len(kept)
            if kept:
                people[person_id] = kept
            else:
                del people[person_id]
    return removed


def forget_conversation(character_id, person_id=None, before=None):
    """Erase one person's turns, or everyone's, and the words kept for their memories (#157);
    returns how many turns were removed. With `before` (epoch seconds) later talk stays."""
    from modules.memory import passages
    from modules.memory.episodic_memory import get_episodic_store

    if before is None:
        passages.forget(get_episodic_store(character_id), person_id)
    path = _path(character_id)
    if not path.exists():
        return 0
    with edit_json(path, _empty()) as data:
        people = _checked(data)["people"]
        if person_id in (None, OWNER_PERSON_ID):
            _discard_opening(data)
        doomed = list(people) if person_id is None else [person_id]
        removed = 0
        for person in doomed:
            turns = people.pop(person, [])
            later = [turn for turn in turns if before is not None and turn["at"] > before]
            removed += len(turns) - len(later)
            if later:
                people[person] = later
        for person, row in list(data.get("checkpoints", {}).items()):
            if person_id in (None, person) and (before is None or row["at"] <= before):
                del data["checkpoints"][person]
    return removed
