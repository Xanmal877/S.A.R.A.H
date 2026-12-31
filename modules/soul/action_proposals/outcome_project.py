"""Which project an approved action's outcome belongs to (#152). Set by the runtime only."""
import logging
import os
from pathlib import Path
import re

from modules.files import shared
from modules.inbox.store import OPERATOR
from modules.memory import local_mark
from modules.memory.json_file_store import strings
from modules.projects import notes, read
from modules.projects.find import Finder
from modules.projects.overview import Overview
from modules.soul.goals import get_goal_store
from modules.soul.goals.own_goals import PROJECT_TEMPLATES

logger = logging.getLogger("OutcomeProject")


def of(character: str, proposal: dict) -> dict:
    """{"project": name} to keep on the proposal, {} when the runtime does not know."""
    try:
        if proposal.get("person_id") not in (None, OPERATOR):
            return {}
        overview = Overview(True, character)
        path, name = _of_goal(character, proposal, overview) or _named(proposal.get("args"), overview)
        if not name:
            return {}
        hidden = path is None or not Finder(False).may_see(path)
        return {"project": notes.clean(name, read.NAME_CHARS), **({"project_private": True} if hidden else {})}
    except Exception as e:  # noqa: BLE001 - an outcome is recorded with or without its project
        logger.warning("Project of an outcome left out: %s", type(e).__name__)
        return {}


def _of_goal(character, proposal, overview):
    """(path or None, name) from the goal's cause, or None when the goal is of no project."""
    goal_id = proposal.get("goal_id")
    goal = get_goal_store(character).get_goal(goal_id) if goal_id else None
    if not goal or goal.get("person_id") not in (None, proposal.get("person_id")):
        return None
    cause = goal.get("cause") or {}
    if cause.get("kind") not in PROJECT_TEMPLATES:
        return None
    name = str(cause.get("subject") or "")
    paths = overview.named(name)
    hidden = goal.get(local_mark.FIELD) or len(paths) != 1
    return (None if hidden else paths[0]), name


def _named(args, overview):
    """The one shared project whose path or name the arguments name, else (None, "")."""
    values = list(strings(args))
    wanted = {value.strip().casefold() for value in values}
    found = {path for path, shown in overview.names.items() if shown.casefold() in wanted}
    for value in values:
        for word in (value, *re.split(r"""[\s'"=;:,()<>|&]+""", value)):
            if folder := _holding(word, overview.names):
                found.add(folder)
    if len(found) != 1:
        return None, ""
    path = found.pop()
    return path, overview.names[path]


def _holding(word: str, projects):
    """The innermost project at or above an absolute path, or None."""
    if not word.startswith(("/", "~/")):
        return None
    path = Path(os.path.normpath(os.path.expanduser(word)))
    return next((folder for folder in (path, *path.parents) if folder in projects), None)
