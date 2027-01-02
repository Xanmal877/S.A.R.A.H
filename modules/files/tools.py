"""The model's side of modules/files/search.py. Which folders a call sees depends on
who is reasoning, and only the orchestrator says "local": unsaid means cloud."""
from contextvars import ContextVar

from modules.files import changes, hands, search, shared

local_caller = ContextVar("shared_files_local_caller", default=False)


def find_files(name: str, folder: str = ""):
    if folder:
        return search.newest(folder, local=local_caller.get())
    return search.find(name, local=local_caller.get())


def search_files(text: str):
    return search.search(text, local=local_caller.get())


def _writable_file(path: str):
    """(file, how it is now) when she could later move or bin what she is about to read."""
    writes = shared.writable()
    found = search._resolve(path, local_caller.get()) if writes else None
    if not found or found[0] not in writes:
        return None
    try:
        return found[1], found[1].stat()
    except OSError:
        return None


def read_shared_file(path: str, start_line: int = 1, lines: int = search.MAX_LINES):
    from modules.memory import episode_source  # it reaches this module through the episode tools

    seen = _writable_file(path)
    result = search.read(path, start_line, lines, local=local_caller.get())
    if seen and result != search.NOT_READ:
        changes.note_seen(seen[0], changes.stamp(seen[1]))
    episode_source.note_file(path, start_line, lines, local_caller.get())
    return result


_DID = {"wrote": "Wrote {to} ({bytes} bytes)", "moved": "Moved {from} to {to}", "binned": "Put {from} in the bin"}


def _said(result: dict) -> str:
    """What a model is told about one of hands' results."""
    if not result["ok"]:
        return f"Error: {result['error']}."
    if result["did"] == "undone":
        where = "is back" if result["path"] else "is in the bin"
        return f"Undone, change {result['change']}: {result['name']} {where}. Checked on disk."
    return f"{_DID[result['did']].format_map(result)}. Checked on disk. Change {result['change']}; it can be undone."


def write_new_file(folder_or_path: str, name: str, text: str):
    return _said(hands.write(folder_or_path, name, text))


def move_shared_file(path: str, to: str):
    return _said(hands.move(path, to))


def bin_shared_file(path: str):
    return _said(hands.to_bin(path))


def undo_file_change(number: int):
    return _said(hands.undo(number))
