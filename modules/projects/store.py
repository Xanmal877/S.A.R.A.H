"""projects.json: the commit each project was at when it was last looked at."""
from datetime import datetime
import logging
from pathlib import Path

from modules.memory.json_file_store import _read_json, edit_json, state_dir

logger = logging.getLogger("Projects")

VERSION = 1


def path_for(character) -> Path:
    return Path(state_dir(character)) / "projects.json"


def _empty():
    return {"version": VERSION, "projects": {}}


def _is_mark(mark) -> bool:
    return (isinstance(mark, dict) and isinstance(mark.get("commit"), str)
            and isinstance(mark.get("at"), str))


def read(character) -> dict:
    """{project path: mark}. Raises ValueError if the file cannot be trusted."""
    marks = _read_json(path_for(character), _empty())["projects"]
    if not all(map(_is_mark, marks.values())):
        raise ValueError("malformed projects file")
    return marks


def count(character) -> int:
    return len(read(character))


def marks(character) -> dict:
    try:
        return read(character)
    except (OSError, ValueError, RecursionError) as e:
        logger.warning("Last-look marks left out: %s", type(e).__name__)
        return {}


def move(character, projects, now=None) -> None:
    """Remember where these projects stand. An unreadable file is left as it is."""
    at = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
    seen = {str(p.path): {"commit": p.head, "at": at} for p in projects if p.head and not p.problem}
    if not seen:
        return
    try:
        with edit_json(path_for(character), _empty()) as data:
            data["projects"].update(seen)
    except (OSError, ValueError, RecursionError) as e:
        logger.warning("Could not save the last-look marks: %s", type(e).__name__)
