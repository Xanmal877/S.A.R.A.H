"""The owner's Ollama Cloud key (#93). Typed at a hidden prompt or taken from a file, kept in one private file
under the state root, sent only to ollama.com, and never part of a backup."""
import os
from pathlib import Path
import re
import tempfile

from modules import audit_log
from modules.memory.json_file_store import private_dirs, state_root

OLLAMA_CLOUD_URL = "https://ollama.com"
OLLAMA_KEY_REFUSED = ("Error: Ollama Cloud refused the request: the saved key is missing or no longer "
                      "valid (run `sarah_ctl.py ollama-key`).")

NAME = "ollama_api_key"


def _path() -> Path:
    return Path(state_root(), NAME)


def usable(key) -> bool:
    return isinstance(key, str) and 8 <= len(key) <= 512 and key.isascii() and all(
        c.isprintable() and not c.isspace() for c in key)


def from_text(text: str) -> str:
    """The key in what was typed or a one-line file: KEY, or NAME=KEY."""
    line = text.lstrip("\ufeff").strip()
    match = re.fullmatch(r"""(?:[A-Za-z_][\w .-]*?\s*[=:]\s*)?["']?([^\s"'=]+)["']?""", line)
    if match is None or not usable(match[1]):
        raise ValueError("that does not look like one key")
    return match[1]


def read() -> str | None:
    try:
        key = _path().read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return key if usable(key) else None


def save(key: str) -> None:
    if not usable(key):
        raise ValueError("that does not look like a key")
    path = _path()
    private_dirs(path.parent)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{NAME}-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(key + "\n")
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
    # A state root with no log yet gets none from this: tests/test_ollama_cloud_key.py pins its contents.
    if audit_log.names():
        audit_log.note("key.saved", NAME, actor="operator")


def forget() -> bool:
    try:
        _path().unlink()
    except FileNotFoundError:
        return False
    audit_log.note("key.deleted", NAME, actor="operator")
    return True
