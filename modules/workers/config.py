"""What a worker may do is his alone to say: "workers" in hive_config.json, none by default."""
import os
import re

from modules.hive import config

TASK = "{task}"
TASK_CHARS = 2000
AT_ONCE_MOST = 3
MINUTES_MOST = 1440
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
_KEYS = {"run", "in", "minutes", "what", "changes", "cloud", "task", "instead"}


def _argv(run):
    return isinstance(run, list) and bool(run) and all(isinstance(a, str) and a and "\0" not in a for a in run)


def _folder(path):
    if not isinstance(path, str):
        return False
    path = os.path.expanduser(path)
    return os.path.isabs(path) and os.path.isdir(path)


def _task_problem(spec):
    run = spec["run"]
    marks = [a for a in run if TASK in a]
    if spec.get("task") not in (None, "stdin"):
        return '"task" can only be "stdin"'
    if not marks:
        return ""
    if marks != [TASK] or spec.get("task"):
        return f"{TASK} stands once, as a whole argument, and not together with stdin"
    if "--" not in run[:run.index(TASK)]:
        return f'{TASK} comes after "--"'
    return ""


_RULES = (
    (lambda s: _argv(s.get("run")), '"run" is a list of arguments'),
    (lambda s: _folder(s.get("in")), '"in" is a folder that exists, as a full path'),
    (lambda s: type(s.get("minutes")) is int and 0 < s["minutes"] <= MINUTES_MOST,
     f'"minutes" is a whole number from 1 to {MINUTES_MOST}'),
    (lambda s: isinstance(s.get("what"), str) and bool(s["what"].strip()), '"what" is one sentence'),
    (lambda s: all(type(s.get(key, False)) is bool for key in ("changes", "cloud")),
     '"changes" and "cloud" are true or false'),
    (lambda s: isinstance(s.get("instead", ""), str), '"instead" is the name of another worker'),
)


def problem(name, spec) -> str:
    """Why this worker cannot be used; "" when it can."""
    if not _NAME.fullmatch(str(name)):
        return "its name is letters, digits, - and _"
    if not isinstance(spec, dict):
        return "it takes a group of settings"
    if unknown := sorted(set(spec) - _KEYS):
        return f"unknown setting {unknown[0][:40]!r}"
    return next((why for fits, why in _RULES if not fits(spec)), "") or _task_problem(spec)


def _configured() -> dict:
    found = config.load_config().get("workers")
    return found if isinstance(found, dict) else {}


def workers() -> dict:
    return {name: spec for name, spec in _configured().items() if not problem(name, spec)}


def at_once() -> int:
    n = config.load_config().get("at_once", 1)
    return n if type(n) is int and 0 < n <= AT_ONCE_MOST else 1


def named(word: str, task: str) -> str:
    """The configured name he means by `word`, when that worker takes a task exactly if one is given."""
    return next((name for name, spec in workers().items()
                 if name.casefold() == word.casefold() and takes_task(spec) == bool(task)), "")


def takes_task(spec) -> bool:
    return TASK in spec["run"] or spec.get("task") == "stdin"


def changes_nothing(name) -> bool:
    """He marked it "changes": false; without that it counts as changing things."""
    return workers().get(name, {}).get("changes") is False


def instead(name) -> str:
    """The other configured worker he says can do the same; "" when he names none."""
    other = workers().get(name, {}).get("instead", "")
    return other if other != name and other in workers() else ""


def cloud(name) -> bool:
    return workers().get(name, {}).get("cloud") is True
