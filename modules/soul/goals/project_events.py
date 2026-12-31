"""What his projects in shared folders show (#141). git only; nothing of a project is run."""

from datetime import datetime, time, timedelta
from pathlib import Path
import re
import time as clock

from modules.files import search
from modules.inbox import store as inbox
from modules.memory import local_mark
from modules.projects import read, store
from modules.projects.find import Finder
from modules.projects.git import Git, GitFailed, OutOfTime
from modules.projects.overview import Overview

SECONDS = 8.0
LOOK_EVERY = 600.0
_looked = {}  # {character: (when, what was seen)}; git over every project is not free
SOON = timedelta(hours=48)
RESULT_LINE_CHARS = 300
_MARKED = re.compile(r"\b(release|deadline)\b", re.IGNORECASE)
_FAILED = re.compile(r"(?<!\b0 )(?<!\bno )\b(fail|failed|failure|failures|error|errors)\b", re.IGNORECASE)


def recent(character_id: str) -> dict:
    """The last look, or a new one after ten minutes."""
    now = clock.monotonic()
    when, seen = _looked.get(character_id, (None, None))
    if when is None or now - when >= LOOK_EVERY:
        seen = observe(character_id)
        _looked[character_id] = now, seen
    return seen


def observe(character_id: str, now: datetime = None) -> dict:
    """{kind: {project name: extra goal fields}}; None for a kind that could not be looked at."""
    try:
        deadline = clock.monotonic() + SECONDS
        overview = Overview(True, character_id)
        projects = _read(overview, deadline)
        if projects is None:
            return {"project-problem": None, "deadline-near": None}
        cloud = Finder(False)
        hidden = {p.name: {} if cloud.may_see(p.path) else {local_mark.FIELD: True} for p in projects}
        watched = store.watches(character_id)
        broken = {p.name: hidden[p.name] for p in projects if _broken(p, watched.get(str(p.path)), deadline)}
    except (OSError, ValueError, OutOfTime):
        return {"project-problem": None, "deadline-near": None}
    return {"project-problem": broken,
            "deadline-near": _deadlines(character_id, projects, hidden, now or datetime.now())}


def _read(overview: Overview, deadline: float):
    """Every project, or None when the look was cut short: what is missing is then unknown."""
    projects = []
    for path, name in overview.names.items():
        project = read.read(path, deadline, overview.finder.may_see)
        if project.problem.startswith("not read"):
            return None
        project.name = name
        projects.append(project)
    return None if overview.finder.cut else projects


def _broken(project, result_file, deadline: float) -> bool:
    if project.problem:
        return False
    return bool(project.operation or _conflict_markers(project.path, deadline)
                or result_file and _last_run_failed(project.path, result_file))


def _conflict_markers(path: Path, deadline: float) -> bool:
    """A tracked file that holds both ends of a conflict."""
    git = Git(path, deadline)
    try:
        git.disable_filters()
        found = git.run("grep", "-l", "-I", "--no-textconv", "--no-recurse-submodules", "--all-match",
                        "-e", "^<<<<<<< ", "-e", "^>>>>>>> ", ok=(0, 1))
    except OutOfTime:
        raise
    except GitFailed:
        return False
    return bool(found)


def _last_run_failed(project: Path, result_file: str) -> bool:
    target = project / result_file
    try:
        with search._open_dir(target.parent) as fd:
            loaded = search._load(fd, target.name)
    except OSError:
        return False
    lines = [line for line in (loaded[0] if loaded else "").splitlines() if line.strip()]
    return bool(lines) and _FAILED.search(lines[-1][:RESULT_LINE_CHARS]) is not None


def _due_soon(item: dict, now: datetime) -> bool:
    if item["state"] != "open" or not item["due"]:
        return False
    day = datetime.fromisoformat(item["due"]).date()
    due = datetime.combine(day, time.fromisoformat(item.get("at") or "23:59"))
    return day >= now.date() and due - now <= SOON


def _deadlines(character_id: str, projects: list, hidden: dict, now: datetime):
    """Projects with work not yet committed or pushed whose release or deadline of his is near."""
    try:
        rows = inbox.read(character_id)["people"].get(inbox.OPERATOR, {}).get("items", [])
    except (OSError, ValueError):
        return None
    near = [item for item in rows
            if _due_soon(item, now) and _MARKED.search(f"{item['text']} {item['next_step']}")]
    found = {}
    for project in projects:
        names = {project.name.casefold(), project.path.name.casefold()}
        mine = [item for item in near if item["project"].casefold() in names]
        if mine and not project.problem and (project.changed or project.untracked or project.ahead):
            private = any(item.get(local_mark.FIELD) for item in mine)
            found[project.name] = {local_mark.FIELD: True} if private else hidden[project.name]
    return found
