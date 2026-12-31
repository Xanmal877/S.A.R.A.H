from contextlib import contextmanager
import fcntl
from io import StringIO
import json
import logging
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile


logger = logging.getLogger("JsonFileStore")

ALL_PEOPLE = object()


def private_dirs(path):
    """Create `path` and every missing parent as 0700; existing directories are left alone."""
    path = Path(path)
    if not path.is_dir():
        private_dirs(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)


@contextmanager
def locked_json(path):
    """Lock a stable sidecar across the whole read-modify-replace operation."""
    path = Path(path)
    private_dirs(path.parent)
    with open(path.with_name(path.name + ".lock"), "ab", opener=_private_open) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path


def _private_open(path, flags):
    return os.open(path, flags, 0o600)


class StateBusy(RuntimeError):
    """Another daemon, or a restore, is using this state root."""


@contextmanager
def daemon_lock():
    """Held by the daemon for its whole life and by a restore while it swaps the
    state. The lock is on the state root directory itself, so it leaves no file."""
    root = state_root()
    private_dirs(root)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StateBusy(f"a Sarah daemon or a restore is using {root}") from None
        yield
    finally:
        os.close(fd)


def strings(value):
    """Every text inside a JSON value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for inner in (*value, *value.values()) if isinstance(value, dict) else value:
            yield from strings(inner)


def open_private_sqlite(path) -> sqlite3.Connection:
    path = Path(path)
    private_dirs(path.parent)
    _tighten(path.parent, 0o700)
    try:
        # Never open() an existing database: closing that fd drops SQLite's POSIX locks.
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    except FileExistsError:
        _tighten(path, 0o600)
    return sqlite3.connect(path)


def forgotten_tombstone(reason, at, by="operator") -> str:
    return json.dumps({"forgotten": {"at": at, "reason": reason, "by": by}})


def compact_after_erase(conn):
    """Rewrite the file so copies left in free pages by earlier writes go too."""
    try:
        conn.execute("VACUUM")
    except sqlite3.Error as e:
        logger.warning("Forgotten, but could not compact the database (%s); "
                       "older copies may remain in the file", e)


def _tighten(path, mode):
    if os.stat(path).st_mode & 0o777 & ~mode:
        os.chmod(path, mode)


def write_json_atomic(path, data, *, compact=False):
    """`compact` is for large files rewritten often: the same data in fewer bytes."""
    path = Path(path)
    private_dirs(path.parent)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            text = StringIO()  # one write to the file, not one per JSON token
            json.dump(data, text, **({"separators": (",", ":")} if compact else {"indent": 2}))
            stream.write(text.getvalue())
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def state_root() -> Path:
    base = os.environ.get("SARAH_STATE_DIR", os.path.expanduser("~/.sarah"))
    return Path(base).expanduser().resolve()


def state_dir(character_id: str) -> str:
    """Base directory for a character's persistent state.

    Defaults to ~/.sarah/state/{character_id} (matching identity_state and
    mental_state persistence). SARAH_STATE_DIR overrides the root so tests and
    alternate deployments can point state elsewhere without touching the real
    ~/.sarah tree.
    """
    if (not isinstance(character_id, str) or not character_id.strip()
            or character_id in (".", "..") or "/" in character_id or "\x00" in character_id):
        raise ValueError("Expected a single character ID")
    directory = state_root() / "state" / character_id
    if directory.is_symlink():
        raise ValueError("Character state cannot alias another directory")
    return str(directory)


def character_store(cache, factory, character_id):
    key = state_dir(character_id)
    if key not in cache:
        cache[key] = factory(character_id=character_id)
    return cache[key]


def _read_json(path, default):
    """Load a file shaped like `default`, or `default` itself when absent."""
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return default
    valid = type(data) is type(default)
    if valid and isinstance(default, dict):
        valid = (all(type(data.get(key)) is type(value) for key, value in default.items())
                 and ("version" not in default or data["version"] == default["version"]))
    if not valid:
        raise ValueError("Unsupported or malformed state file")
    return data


def load_json(path, default):
    """Committed state for reading. An unreadable file reads as empty."""
    try:
        return _read_json(path, default)
    except (OSError, ValueError) as e:
        logger.warning("Could not load %s: %s", path, e)
        return default


@contextmanager
def edit_json(path, default, *, only_if_changed=False):
    """Change the latest committed state under its lock. Never replaces an unreadable file."""
    with locked_json(path):
        data = _read_json(path, default)
        before = json.dumps(data) if only_if_changed and os.path.exists(path) else None
        yield data
        if before is None or json.dumps(data) != before:
            write_json_atomic(path, data)
