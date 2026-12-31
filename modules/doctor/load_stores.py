"""Loads every store of the state root named by SARAH_STATE_DIR without changing it.
Prints only which store failed and with what kind of error, never what is stored."""
from contextlib import nullcontext
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys

from modules import restore_drill
from modules.memory import json_file_store

_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
_CHANGES = {"os.rename", "os.remove", "os.mkdir", "os.rmdir", "os.chmod", "os.chown", "os.truncate",
            "os.link", "os.symlink", "os.utime", "shutil.rmtree", "socket.connect", "socket.bind",
            "subprocess.Popen"}


def _refuse_changes(event, args):
    writing = event == "open" and isinstance(args[2], int) and args[2] & _WRITES
    if writing or event in _CHANGES:
        raise PermissionError(f"the doctor does not allow {event}")


def _read_only_sqlite(path):
    path = Path(path).absolute()
    if not path.exists():
        return sqlite3.connect(":memory:")
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


READ_ONLY = {
    "locked_json": lambda path: nullcontext(Path(path)),
    "private_dirs": lambda path: None,
    "write_json_atomic": lambda path, data: None,
    "open_private_sqlite": _read_only_sqlite,
}


def _make_read_only():
    """The loaders lock, tidy and save as they read; here those steps do nothing."""
    for name, module in list(sys.modules.items()):
        if name.startswith("modules."):
            for attribute, stand_in in READ_ONLY.items():
                if hasattr(module, attribute):
                    setattr(module, attribute, stand_in)


def _kind(count, character, warnings) -> str | None:
    warnings.seen.clear()
    try:
        count(character)
    except Exception as e:  # any loader failure is the finding
        return type(e).__name__
    return "unreadable" if warnings.seen else None


def main() -> int:
    folder = json_file_store.state_root() / "state"
    characters = sorted(path.name for path in folder.iterdir() if path.is_dir()) or ["sarah"]
    warnings = restore_drill._Warnings()
    logging.getLogger().handlers = [warnings]
    _make_read_only()
    sys.addaudithook(_refuse_changes)
    results = [(character, label, _kind(count, character, warnings))
               for character in characters for label, count in restore_drill.STORES]
    print(json.dumps(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
