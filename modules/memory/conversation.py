"""Bounded, short-lived transcript of each caller's recent conversation."""
import logging
import time
from pathlib import Path

from modules.memory import local_mark
from modules.memory.json_file_store import _read_json, edit_json, state_dir
from modules.redaction import redact

logger = logging.getLogger("Conversation")

MAX_TURNS = 20
MAX_AGE_S = 24 * 60 * 60
MAX_TEXT_CHARS = 2000


def _path(character_id):
    return Path(state_dir(character_id)) / "conversations.json"


def _empty():
    return {"version": 1, "people": {}}


def _is_turn(turn):
    return (isinstance(turn, dict) and type(turn.get("at")) in (int, float)
            and isinstance(turn.get("user"), str) and isinstance(turn.get("reply"), str))


def _checked(data):
    for turns in data["people"].values():
        if not isinstance(turns, list) or not all(map(_is_turn, turns)):
            raise ValueError("Unsupported or malformed state file")
    return data


def _fresh(turns, now):
    return [turn for turn in turns if now - turn["at"] < MAX_AGE_S]


def _prune(people, now):
    for person_id in list(people):
        people[person_id] = _fresh(people[person_id], now)[-MAX_TURNS:]
        if not people[person_id]:
            del people[person_id]


def _stored_text(text):
    return redact(text)[:MAX_TEXT_CHARS]


def record_turn(character_id, person_id, user_text, reply, *, local=None):
    """`local`: whether a local model wrote the reply (None = unknown)."""
    with edit_json(_path(character_id), _empty()) as data:
        people = _checked(data)["people"]
        now = time.time()
        turn = {"at": now, "user": _stored_text(user_text), "reply": _stored_text(reply), "local": local}
        people.setdefault(person_id, []).append(local_mark.mark(turn))
        _prune(people, now)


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
    picked = []
    turns = people.get(person_id, [])
    if local_model is False:
        turns = [turn for turn in turns if turn.get("local") is False]
    for turn in reversed(_fresh(turns, time.time())):
        max_chars -= len(turn["user"]) + len(turn["reply"])
        if len(picked) >= limit or max_chars < 0:
            break
        picked.append(turn)
    return picked[::-1]


def erase_turns_where(character_id, doomed):
    """Erase every turn `doomed(turn)` picks; returns how many were removed."""
    path = _path(character_id)
    if not path.exists():
        return 0
    removed = 0
    with edit_json(path, _empty()) as data:
        people = _checked(data)["people"]
        for person_id, turns in list(people.items()):
            kept = [turn for turn in turns if not doomed(turn)]
            removed += len(turns) - len(kept)
            if kept:
                people[person_id] = kept
            else:
                del people[person_id]
    return removed


def forget_conversation(character_id, person_id=None):
    """Erase one person's turns, or everyone's; returns how many were removed."""
    path = _path(character_id)
    if not path.exists():
        return 0
    with edit_json(path, _empty()) as data:
        people = _checked(data)["people"]
        doomed = list(people) if person_id is None else [person_id]
        removed = sum(len(people.pop(person, [])) for person in doomed)
    return removed
