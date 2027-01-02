"""Which project a question or a deed is about (#195). Code decides it, from names it already holds:
the projects of stored memories and of the git folders he shared. Never from a model."""
from functools import lru_cache
import re
import time

from modules.memory import local_mark
from modules.memory.sqlite_reader import read_rows

_FOLDERS_FRESH_SECONDS = 60
_EPISODES = "SELECT DISTINCT project AS name FROM episodes WHERE project IS NOT NULL"
_FACTS = ("SELECT DISTINCT CASE WHEN json_valid(metadata_json) THEN "
          "json_extract(metadata_json, '$.project') END AS name FROM facts")


def name_of(text) -> str:
    return " ".join(str(text or "").split()).casefold()


def _words(text) -> str:
    return " ".join(re.findall(r"[^\W_]+", str(text).casefold()))


@lru_cache(maxsize=4)
def _folder_names(local: bool, folders: tuple, minute: int) -> frozenset:
    from modules.projects.find import Finder

    return frozenset(path.name for path in Finder(local).repositories())


def _shared_names() -> frozenset:
    from modules.files import shared

    folders = tuple(sorted(shared.load().items()))
    if not folders:
        return frozenset()
    return _folder_names(not local_mark.cloud(), folders, int(time.monotonic() // _FOLDERS_FRESH_SECONDS))


def _stored(character: str) -> set:
    from modules.memory.episodic_memory import get_episodic_store
    from modules.memory.semantic_memory import get_semantic_store

    rows = read_rows(get_episodic_store(character).storage_path, _EPISODES, [])
    rows += read_rows(get_semantic_store(character).storage_path, _FACTS, [])
    return {row["name"] for row in rows if isinstance(row["name"], str)}


def _named(text, character: str) -> dict:
    """{name: its words} for the known projects the text names; the longer of two overlapping names wins."""
    said = f" {_words(text)} "
    if not said.strip():
        return {}
    found = {}
    for name in _stored(character) | _shared_names():
        words = _words(name)
        # Her own name is how he addresses her, not a project he means.
        if len(words) >= 3 and words.replace(" ", "") != character and f" {words} " in said:
            found[name_of(name)] = f" {words} "
    return {name: words for name, words in found.items()
            if not any(words != other and words in other for other in found.values())}


def asked(text, character: str) -> set:
    """The projects a question names: recall then leaves out every other one's rows."""
    return set(_named(text, character))


def about(text, character: str) -> str:
    """The one project his words are about, or "" for none or several."""
    found = _named(text, character)
    return min(found) if len(set(found.values())) == 1 else ""
