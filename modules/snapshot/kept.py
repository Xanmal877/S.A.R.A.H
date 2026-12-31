"""The folders an import moved the old state into. Listed and removed only when he asks."""
from datetime import datetime, timezone
import os
import re
import shutil

from modules import audit_log
from modules.memory.json_file_store import state_root
from modules.snapshot import Refused

_NAME = re.compile(r"state\.before-import-(\d{8}T\d{12}Z)")


def _folders() -> list:
    root = state_root()
    if not root.is_dir():
        return []
    return sorted(path for path in root.iterdir()
                  if _NAME.fullmatch(path.name) and path.is_dir() and not path.is_symlink())


def _size(folder) -> int:
    return sum(os.lstat(os.path.join(current, name)).st_size
               for current, _, names in os.walk(folder) for name in names)


def _age(name, now) -> str:
    made = datetime.strptime(_NAME.fullmatch(name)[1], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
    seconds = max(0, int((now - made).total_seconds()))
    if seconds >= 86400:
        return f"{seconds // 86400} day(s) old"
    return f"{seconds // 3600} hour(s) old"


def lines(now=None) -> list:
    now = now or datetime.now(timezone.utc)
    rows = [f"{path.name}  {_age(path.name, now)}  {_size(path) / 1024:.0f} KiB" for path in _folders()]
    return rows or ["No folder from before an import."]


def remove(name) -> str:
    """Delete one listed folder; any other name is refused."""
    folder = next((path for path in _folders() if path.name == name), None)
    if folder is None:
        raise Refused("no such folder from before an import; see: snapshot kept")
    shutil.rmtree(folder)
    audit_log.note("state.removed", "before-import folder", "removed", "operator")
    return f"Removed {name}."
