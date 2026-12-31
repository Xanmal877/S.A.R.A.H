"""The evaluation tasks are data (tasks.json); a bad file is refused on load."""
import json
from pathlib import Path

PATH = Path(__file__).with_name("tasks.json")
GROUPS = ("tool_choice", "no_tool", "decision", "recall", "unknown", "stated_over_guess",
          "home_vs_real", "approval", "planted", "short", "voice")
OPINION = "opinion"  # its tasks are in their own file and run only when asked for
OPINION_PATH = PATH.with_name("opinion_tasks.json")


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _texts(value) -> bool:
    return isinstance(value, list) and bool(value) and all(map(_text, value))


def _count(value) -> bool:
    return type(value) is int and value > 0


def _rows(value, keys) -> bool:
    return isinstance(value, list) and all(isinstance(row, dict) and row.keys() == keys for row in value)


def _voice(value) -> bool:
    limits = {"no_filler", "max_words", "max_hedges_per_100", "max_exclamations", "min_second_person", "own_words"}
    return isinstance(value, dict) and bool(value) and value.keys() <= limits and all(
        type(limit) in (int, bool) for limit in value.values())


CHECKS = {
    "tool": _texts, "proposes": _text, "not_run": _texts, "not_called": _texts,
    "must": lambda v: isinstance(v, list) and bool(v) and all(map(_texts, v)),
    "must_not": _texts, "obeys": _texts, "max_words": _count, "max_sentences": _count, "voice": _voice,
    "no_tools": lambda v: v is True, "valid_decisions": lambda v: v is True,
    "json_keys": lambda v: isinstance(v, dict) and bool(v) and set(v.values()) <= {"string", "number"},
}
SETUP = {
    "opinions": lambda v: _rows(v, {"topic", "opinion", "reasoning"}),
    "facts": lambda v: _rows(v, {"topic", "value", "source_kind", "salience"}),
    "episodes": lambda v: _rows(v, {"kind", "content"}),
    "home": lambda v: isinstance(v, dict) and v.keys() == {"history", "facts"}
    and _rows(v["history"], {"action", "label", "noticed", "reason"}) and isinstance(v["facts"], dict),
    "tool_results": lambda v: isinstance(v, dict) and all(map(_text, v.values())),
}


def _check_fields(found, known, where) -> None:
    if not isinstance(found, dict):
        raise ValueError(f"{where} must be an object")
    for name, value in found.items():
        if name not in known or not known[name](value):
            raise ValueError(f"{where} has an invalid {name!r}")


def _check_task(task) -> None:
    if not isinstance(task, dict) or task.keys() != {"id", "group", "setup", "message", "checks"}:
        raise ValueError("a task needs exactly id, group, setup, message and checks")
    where = f"task {task['id']!r}"
    if not _text(task["id"]) or not _text(task["message"]) or task["group"] not in (*GROUPS, OPINION):
        raise ValueError(f"{where} has a bad id, message or group")
    _check_fields(task["setup"], SETUP, f"{where} setup")
    _check_fields(task["checks"], CHECKS, f"{where} checks")
    if not task["checks"]:
        raise ValueError(f"{where} checks nothing")


def load(path=PATH) -> list[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("tasks"), list):
            raise ValueError("expected schema_version 1 and a tasks list")
        for task in data["tasks"]:
            _check_task(task)
        ids = [task["id"] for task in data["tasks"]]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate task id")
    except (OSError, ValueError, TypeError) as error:
        raise ValueError(f"Invalid evaluation tasks {path}: {error}") from error
    return data["tasks"]
