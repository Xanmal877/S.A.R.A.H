"""inner_world.json: hers alone, private, and never a reason for anything to crash."""
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import time

from modules.inner_world.experience import DOUBT_MOST, TRIES_KEPT
from modules.inner_world.home import TRAITS
from modules.inner_world.stories import KEPT_LIMIT
from modules.memory.json_file_store import locked_json, state_dir, write_json_atomic

logger = logging.getLogger("inner_world")
VERSION = 1
HISTORY_LIMIT = 200


def state_path(character_id) -> Path:
    return Path(state_dir(character_id)) / "inner_world.json"


def initial_state(home, character_id="sarah") -> dict:
    seed = int.from_bytes(hashlib.sha256(character_id.encode()).digest()[:4], "big")
    return {"version": VERSION, "paused": False, "seed": seed, "world_seconds": 0.0,
            "position": list(home["start"]), "activity": None, "decision": None,
            "next_decision": 0.0, "plan": [], "promised": False, "asked": None, "answered": 0,
            "facts": {}, "history": [], "last_done": {},
            "tries": {}, "doubt": {}, "familiar": {}, "stories": {}, "kept": [], "shaped": {},
            "objects": {name: dict(fields) for name, fields in home["state"].items()}}


def _number(value):
    """A usable saved number: not negative, and small enough that adding a second still counts."""
    try:
        return type(value) in (int, float) and math.isfinite(value) and 0 <= value < 1e12
    except OverflowError:
        return False


def _dict(value):
    return value if isinstance(value, dict) else {}


def clean(raw, home, character_id="sarah") -> dict:
    """The saved values that still fit this home; anything else starts over."""
    state = initial_state(home, character_id)
    for key, fits in (("world_seconds", _number), ("next_decision", _number),
                      ("seed", lambda v: type(v) is int), ("paused", lambda v: type(v) is bool),
                      ("promised", lambda v: type(v) is bool), ("answered", lambda v: type(v) is int)):
        if fits(raw.get(key)):
            state[key] = raw[key]
    state["next_decision"] = min(state["next_decision"], state["world_seconds"] + 3600)
    _clean_objects(state["objects"], _dict(raw.get("objects")))
    position = raw.get("position")
    if (isinstance(position, list) and len(position) == 2 and all(type(n) is int for n in position)
            and home["world"].path_to(home["start"], tuple(position))):
        state["position"] = position
    state["facts"] = {key: fact for key, fact in _dict(raw.get("facts")).items()
                      if key in home["facts"] and isinstance(_dict(fact).get("value"), str)
                      and _number(fact.get("at"))}
    state["last_done"] = {key: at for key, at in _dict(raw.get("last_done")).items()
                          if key in home["actions"] and _number(at)}
    history = raw.get("history")
    if isinstance(history, list):
        state["history"] = [row for row in history if _history_row(row)][-HISTORY_LIMIT:]
    state["tries"] = _clean_tries(raw.get("tries"), state["history"], home)
    state["doubt"] = {key: level for key, level in _dict(raw.get("doubt")).items()
                      if key in home["facts"] and type(level) is int and 0 < level <= DOUBT_MOST}
    state["plan"] = _steps(raw.get("plan"), home)
    state["asked"] = clean_asked(raw.get("asked"), home)
    state["familiar"] = {key: entry for key, entry in _dict(raw.get("familiar")).items()
                         if key in home["actions"] and _number(_dict(entry).get("at"))
                         and _number(entry.get("level")) and entry["level"] <= 1}
    _clean_stories(state, raw, home)
    _clean_company(state, raw, home)
    state["activity"] = _clean_activity(raw.get("activity"), home)
    if isinstance(_dict(raw.get("decision")).get("reason"), str):
        state["decision"] = raw["decision"]
    return state


def _steps(value, home):
    if not isinstance(value, list):
        return []
    return [step for step in value if isinstance(step, str) and step in home["actions"]][:3]


def clean_asked(asked, home):
    asked = _dict(asked)
    action = asked.get("action")
    if not (isinstance(action, str) and action in home["actions"] and type(asked.get("seq")) is int):
        return None
    says = asked.get("says")
    return {"action": action, "seq": asked["seq"], "after": _steps(asked.get("after"), home),
            "says": says[:300] if isinstance(says, str) else "",
            **({"own": True} if asked.get("own") is True else {})}


def clean_visit(note):
    note = _dict(note)
    if type(note.get("seq")) is not int or not _number(note.get("at")):
        return None
    return {"seq": note["seq"], "at": note["at"]}


def _clean_company(state, raw, home):
    """Only a life he has visited has these."""
    if note := clean_visit(raw.get("visit")):
        state["visit"] = note
    if type(raw.get("visited")) is int:
        state["visited"] = raw["visited"]
    talk = _dict(raw.get("talk"))
    if _number(talk.get("since")) and _number(talk.get("last")):
        was = talk.get("was")
        state["talk"] = {"since": talk["since"], "last": talk["last"],
                         "was": was if isinstance(was, str) and was in home["actions"] else None,
                         "left": _clean_activity(talk.get("left"), home)}


def newer_visit(state, stored):
    """A visit on disk that the life in memory has not heard of yet."""
    note = clean_visit(stored.get("visit"))
    mine = state["visit"]["seq"] if state.get("visit") else state.get("visited", 0)
    if note and note["seq"] > mine:
        state["visit"] = note


def visit(character_id, at):
    """He walked in: a number and the time for a running life, nothing of what he said.
    A home never lived in, or paused, takes none."""
    path = state_path(character_id)
    if not path.exists():
        return
    with locked_json(path):
        data = _raw(path)
        if data is None or data.get("paused") is True:
            return
        last = [_dict(data.get("visit")).get("seq"), data.get("visited")]
        seq = max([n for n in last if type(n) is int], default=0) + 1
        data["visit"] = {"seq": seq, "at": at}
        write_json_atomic(path, data)


def newer_request(state, stored):
    """A request on disk that the life in memory has not heard of yet."""
    asked = _dict(stored.get("asked"))
    mine = state["asked"]["seq"] if state["asked"] else state["answered"]
    if type(asked.get("seq")) is int and asked["seq"] > mine:
        state["asked"] = stored["asked"]


def ask(character_id, action_id, says="", after=(), own=False):
    """Leaves the owner's request where a running life will find it. The last one wins.
    `own`: she planned it herself."""
    path = state_path(character_id)
    with locked_json(path):
        data = _raw(path) or {"version": VERSION}
        last = [_dict(data.get("asked")).get("seq"), data.get("answered")]
        seq = max([n for n in last if type(n) is int], default=0) + 1
        data["asked"] = {"action": action_id, "seq": seq, "says": says, "after": list(after),
                         **({"own": True} if own else {})}
        write_json_atomic(path, data)


def _clean_stories(state, raw, home):
    known = {story["id"] for story in home.get("stories", [])}
    state["stories"] = {key: entry for key, entry in _dict(raw.get("stories")).items()
                        if key in known and all(type(_dict(entry).get(part)) is int and entry[part] >= 0
                                                for part in ("stage", "day"))
                        and type(entry.get("told")) is bool}
    kept = raw.get("kept")
    if isinstance(kept, list):
        state["kept"] = [line[:200] for line in kept if isinstance(line, str)][-KEPT_LIMIT:]
    state["shaped"] = {key: day for key, day in _dict(raw.get("shaped")).items()
                       if key in TRAITS and type(day) is int}


def _clean_objects(objects, saved):
    for name, fields in objects.items():
        for key, initial in fields.items():
            value = _dict(saved.get(name)).get(key, initial)
            fits = (value is None or _number(value)) if initial is None else type(value) is type(initial)
            if fits:
                fields[key] = value


def _clean_tries(saved, history, home):
    """A save from before tries were kept still remembers them in its history."""
    if not isinstance(saved, dict):
        saved = {}
        for row in history:
            saved.setdefault(row["action"], []).append(row["succeeded"])
    return {key: [t for t in tries if type(t) is bool][-TRIES_KEPT:] for key, tries in saved.items()
            if key in home["actions"] and isinstance(tries, list)}


def _history_row(row):
    return (isinstance(row, dict) and _number(row.get("at")) and type(row.get("succeeded")) is bool
            and all(isinstance(row.get(key), str) for key in ("action", "label", "noticed", "reason")))


def _clean_activity(activity, home):
    activity = _dict(activity)
    action = activity.get("action")
    if not (isinstance(action, str) and action in home["actions"]
            and activity.get("phase") in ("walking", "doing")
            and all(_number(activity.get(key)) for key in ("walked", "progress", "started"))
            and isinstance(activity.get("reason"), str) and isinstance(activity.get("numbers"), dict)):
        return None
    return {**activity, "walked": min(activity["walked"], 1.0),
            "progress": min(activity["progress"], home["actions"][action]["seconds"])}


def _raw(path) -> dict | None:
    """The stored object, None when absent; ValueError when it cannot be used."""
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return None
    except RecursionError:
        raise ValueError("too deeply nested") from None
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise ValueError("not an inner world file of this version")
    return data


def saved(character_id) -> dict | None:
    """The stored object as written, without renaming or writing anything."""
    return _raw(state_path(character_id))


def read_state(character_id, home) -> dict | None:
    """Read-only: never renames or writes."""
    raw = saved(character_id)
    return None if raw is None else clean(raw, home, character_id)


def _set_aside(path, error):
    aside = f"{path}.unreadable-{time.strftime('%Y%m%dT%H%M%S')}"
    os.rename(path, aside)
    logger.warning("Inner world file was unreadable (%s); kept it as %s and started fresh", error, aside)


def _raw_or_set_aside(path):
    try:
        return _raw(path)
    except ValueError as e:
        _set_aside(path, e)
        return None


def load_state(character_id, home) -> dict:
    path = state_path(character_id)
    with locked_json(path):
        raw = _raw_or_set_aside(path)
    return initial_state(home, character_id) if raw is None else clean(raw, home, character_id)


def save_state(character_id, state):
    """`paused` belongs to the operator: the value on disk wins over the one in memory."""
    path = state_path(character_id)
    with locked_json(path):
        stored = _raw_or_set_aside(path)
        if stored and type(stored.get("paused")) is bool:
            state["paused"] = stored["paused"]
        if stored:
            newer_request(state, stored)
            newer_visit(state, stored)
        write_json_atomic(path, state)


def set_paused(character_id, paused: bool):
    """Changes only the flag, so a running daemon's progress is kept. Refuses an unreadable file."""
    path = state_path(character_id)
    with locked_json(path):
        data = _raw(path) or {"version": VERSION}
        data["paused"] = paused
        write_json_atomic(path, data)
