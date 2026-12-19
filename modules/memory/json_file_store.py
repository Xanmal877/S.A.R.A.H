from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


ALL_PEOPLE = object()


@contextmanager
def locked_json(path):
    """Lock a stable sidecar across the whole read-modify-replace operation."""
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "ab", opener=_private_open) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path


def _private_open(path, flags):
    return os.open(path, flags, 0o600)


def write_json_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(data, stream, indent=2)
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


def state_dir(character_id: str) -> str:
    """Base directory for a character's persistent state.

    Defaults to ~/.sarah/state/{character_id} (matching identity_state and
    mental_state persistence). SARAH_STATE_DIR overrides the root so tests and
    alternate deployments can point state elsewhere without touching the real
    ~/.sarah tree.
    """
    base = os.environ.get("SARAH_STATE_DIR", os.path.expanduser("~/.sarah"))
    if (not isinstance(character_id, str) or not character_id.strip()
            or character_id in (".", "..") or "/" in character_id or "\x00" in character_id):
        raise ValueError("Expected a single character ID")
    directory = Path(base).expanduser().resolve() / "state" / character_id
    if directory.is_symlink():
        raise ValueError("Character state cannot alias another directory")
    return str(directory)


def character_store(cache, factory, character_id):
    key = state_dir(character_id)
    if key not in cache:
        cache[key] = factory(character_id=character_id)
    return cache[key]


class JsonFileStore:
    """
    Shared load/save boilerplate for the small JSON-file-backed stores in
    this package (ChangeHistory, PersistentMemory) - previously copy-pasted
    identically in both. Subclasses set self._path and self._default (a
    list or dict, whichever shape their data is) before calling _load().
    """

    def _ensure_dir(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)

    def _load(self, path: str, default):
        if os.path.exists(path):
            try:
                with open(path, "r") as f:
                    return json.load(f)
            except Exception:
                return default
        return default

    def _save(self, path: str, data) -> None:
        with open(path, "w") as f:
            json.dump(data, f, indent=4)
