"""The operator's routines and their last runs, one routines.json per character."""
import os
from contextlib import contextmanager
from pathlib import Path

from modules import audit_log
from modules.memory.json_file_store import _read_json, locked_json, state_dir, write_json_atomic
from modules.routines import tasks, triggers

VERSION = 1
MAX_ROUTINES = 20
MAX_RUNS = 20
MAX_NAME = 60
DEADLINE_MIN = (60, 1, 24 * 60)
RUNTIME_S = (60, 1, 600)
RETRIES = (2, 0, 5)


def path_for(character) -> Path:
    return Path(state_dir(character)) / "routines.json"


def _empty():
    return {"version": VERSION, "next": 1, "routines": []}


def load(character) -> dict:
    """ValueError or OSError when the file cannot be trusted."""
    data = _read_json(path_for(character), _empty())
    try:
        sound = data.get("version") == VERSION and all(map(_sound, data["routines"]))
    except (AttributeError, KeyError, TypeError):
        sound = False
    if not sound:
        raise ValueError("unsupported or malformed routines file")
    return data


def _sound(row) -> bool:
    return ({"id", "name", "on", "runs"} <= row.keys()
            and row["trigger"]["kind"] in ("daily", "every", "once", "event")
            and row["task"]["kind"] in ("tool", "goal", "digest", "briefing"))


def exists(character) -> bool:
    return os.path.lexists(path_for(character))


@contextmanager
def editing(character):
    with locked_json(path_for(character)) as path:
        data = load(character)
        before = repr(data)
        yield data
        if repr(data) != before:
            write_json_atomic(path, data)


def find(data: dict, key) -> dict:
    """By id or name."""
    row = next((r for r in data["routines"] if str(key) in (str(r["id"]), r["name"])), None)
    if row is None:
        raise ValueError(f"there is no routine {str(key)[:MAX_NAME]!r}")
    return row


def _within(value, bounds, what) -> int:
    default, low, high = bounds
    value = default if value is None else value
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{what} is {low} to {high}")
    return value


def add(character, name: str, trigger: dict, task: dict, now: float, *, zone: str = None,
        deadline_min: int = None, max_runtime_s: int = None, retries: int = None,
        notify: bool = False) -> dict:
    name = " ".join(str(name).split())
    if not name or len(name) > MAX_NAME or name.isdigit():
        raise ValueError(f"a name has 1 to {MAX_NAME} characters and is not a number")
    zone = triggers.own_zone() if zone is None else triggers.checked_zone(zone)
    if trigger["kind"] == "once" and not triggers.due_between(trigger, zone, now, float(2 ** 40))[0]:
        raise ValueError("that time has passed")
    row = {"name": name, "trigger": trigger, "task": tasks.checked(character, task), "zone": zone,
           "deadline_s": 60 * _within(deadline_min, DEADLINE_MIN, "a deadline in minutes"),
           "max_runtime_s": _within(max_runtime_s, RUNTIME_S, "a run limit in seconds"),
           "retries": _within(retries, RETRIES, "the number of retries"),
           "notify": bool(notify), "on": True, "since": now, "stops": 0,
           "pending": None, "run_now": None, "seen": None, "runs": []}
    with editing(character) as data:
        if len(data["routines"]) >= MAX_ROUTINES:
            raise ValueError(f"there are already {MAX_ROUTINES} routines")
        if any(r["name"] == name for r in data["routines"]):
            raise ValueError(f"there is already a routine named {name!r}")
        row = {"id": data["next"], **row}
        data["next"] += 1
        data["routines"].append(row)
    _note("added")
    return row


def _note(what: str) -> None:
    audit_log.note("setting.changed", "routines", what, "operator")


def set_on(character, key, on: bool, now: float) -> dict:
    """Off ends a run in flight and drops what waited; on starts from now."""
    with editing(character) as data:
        row = find(data, key)
        if on and not row["on"]:
            row.update(on=True, since=now, seen=None)
        elif not on:
            row.update(on=False, pending=None, run_now=None, stops=row["stops"] + 1)
    _note("on" if on else "off")
    return row


def remove(character, key) -> dict:
    with editing(character) as data:
        row = find(data, key)
        data["routines"].remove(row)
    _note("removed")
    return row


def request_run(character, key, now: float) -> dict:
    """The daemon does the running: one at a time, under the same limits."""
    with editing(character) as data:
        row = find(data, key)
        row["run_now"] = now
    _note("run asked for")
    return row


def note_run(row: dict, run: dict) -> None:
    row["runs"] = [*row["runs"], run][-MAX_RUNS:]
