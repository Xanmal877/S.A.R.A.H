"""The folders the owner shares (#99). Only `sarah_ctl.py files share` adds one;
no model tool can. An unreadable list shares nothing."""
from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path

from modules import audit_log
from modules.memory.json_file_store import locked_json, state_root, write_json_atomic

logger = logging.getLogger("SharedFolders")

PRIVATE_IN_HOME = (".ssh", ".gnupg", ".config", ".local", ".hermes", ".codex")


def _list_path():
    return state_root() / "shared_folders.json"


def real_path(path) -> Path:
    return Path(os.path.realpath(os.path.expanduser(path)))


def blocked_dirs() -> list:
    """Never shared or entered, wherever a link really puts them."""
    return [state_root(), *(real_path(Path("~") / name) for name in PRIVATE_IN_HOME)]


def refusal(path: Path):
    """Why this real path may not be shared, or None."""
    if real_path("~").is_relative_to(path):
        return "the home folder and the folders above it are too wide"
    if any(path.is_relative_to(blocked) for blocked in blocked_dirs()):
        return "it holds Sarah's state or private settings"
    if any(part.startswith(".") for part in path.parts[1:]):
        return "hidden folders are never shared"
    return None


def _still_shareable(path: Path) -> bool:
    """A folder swapped for a link since it was shared is no longer the shared one."""
    return path.is_absolute() and real_path(path) == path and refusal(path) is None


def stored() -> dict:
    """The whole file; empty when there is none or it cannot be read."""
    try:
        data = json.loads(_list_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        logger.warning("Unreadable shared folder list: nothing is shared")
        return {}
    return data if isinstance(data, dict) else {}


def _entries() -> dict:
    """{folder: its entry}. Empty when the list cannot be trusted."""
    try:
        found = {Path(entry["path"]): entry for entry in stored().get("folders", [])}
        return {path: dict(entry, cloud=entry["cloud"] is True)
                for path, entry in found.items() if _still_shareable(path)}
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("Unreadable shared folder list: nothing is shared")
        return {}


def load() -> dict:
    """{folder: may a cloud model see it}."""
    return {path: entry["cloud"] for path, entry in _entries().items()}


def writable() -> set:
    """The shared folders she may also write in (#187)."""
    return {path for path, entry in _entries().items() if entry.get("write") is True}


@contextmanager
def changing():
    """The file's content, saved when the block ends. Sharing and her change records take turns."""
    with locked_json(_list_path()) as path:
        data = stored()
        yield data
        write_json_atomic(path, data)


def _save(data: dict, folders: dict, writes: set) -> None:
    data["folders"] = [{"path": str(path), "cloud": cloud, **({"write": True} if path in writes else {})}
                       for path, cloud in sorted(folders.items())]


def share(path: str, cloud: bool = False, write: bool = None) -> Path:
    """`write` None leaves what the folder already allows: a new share only reads."""
    folder = real_path(path)
    if not folder.is_dir():
        raise ValueError("that is not a folder")
    if reason := refusal(folder):
        raise ValueError(reason)
    with changing() as data:
        folders, writes = load(), writable()
        folders[folder] = cloud is True
        if write is not None:
            writes = writes | {folder} if write else writes - {folder}
        _save(data, folders, writes)
    may = ", write: yes" if folder in writes else ""
    audit_log.note("folder.shared", "folder", ("cloud: yes" if cloud is True else "cloud: no") + may, "operator")
    return folder


def unshare(path: str) -> bool:
    folders = load()
    named = Path(os.path.abspath(os.path.expanduser(path)))
    found = [folder for folder in (named, real_path(path)) if folder in folders]
    if not found:
        return False
    with changing() as data:
        folders = load()
        cloud = folders.pop(found[0], False)
        _save(data, folders, writable())
    audit_log.note("folder.unshared", "folder", "cloud: yes" if cloud else "cloud: no", "operator")
    return True


def containing(path: Path, folders: dict):
    """The innermost shared folder holding path, which decides who may see it."""
    holding = [folder for folder in folders if path.is_relative_to(folder)]
    return max(holding, key=lambda folder: len(folder.parts), default=None)


def any_cloud_folder() -> bool:
    return any(load().values())
