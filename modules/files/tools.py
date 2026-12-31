"""The model's side of modules/files/search.py. Which folders a call sees depends on
who is reasoning, and only the orchestrator says "local": unsaid means cloud."""
from contextvars import ContextVar

from modules.files import search

local_caller = ContextVar("shared_files_local_caller", default=False)


def find_files(name: str):
    return search.find(name, local=local_caller.get())


def search_files(text: str):
    return search.search(text, local=local_caller.get())


def read_shared_file(path: str, start_line: int = 1, lines: int = search.MAX_LINES):
    from modules.memory import episode_source  # it reaches this module through the episode tools

    result = search.read(path, start_line, lines, local=local_caller.get())
    episode_source.note_file(path, start_line, lines, local_caller.get())
    return result
