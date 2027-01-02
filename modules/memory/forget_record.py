"""The record of what she was told to forget (#194): kind, id, time and salted hashes, never the words.

It lives in state/<character>/, so a backup holds it; a restore keeps what both sides hold."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import secrets

from modules.memory.forget_quotes import MIN_CHARS
from modules.memory.json_file_store import edit_json, state_dir, write_json_atomic

FILE = "forgotten.json"
VERSION = 1
replaying = False  # what a replay forgets is on record already
_WORD = re.compile(r"\w+")


def _empty() -> dict:
    return {"version": VERSION, "entries": []}


def path_for(character) -> Path:
    return Path(state_dir(character)) / FILE


def _words(text) -> list:
    return [word.casefold() for word in _WORD.findall(str(text))]


def _digest(salt: str, words: list) -> str:
    return hashlib.sha256(f"{salt}\0{' '.join(words)}".encode("utf-8", "surrogatepass")).hexdigest()


def read(path) -> list:
    """The entries of one record file, oldest first; none when there is no file."""
    path = Path(path)
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != VERSION:
        raise ValueError("the record of what was forgotten has a version this code does not know")
    return sorted(data["entries"], key=lambda entry: entry["at"])


def note(character, kind: str, texts=(), ident=None) -> None:
    """One forgetting, after it happened."""
    if replaying:
        return
    with edit_json(path_for(character), _empty()) as data:
        salt = data["entries"][0]["salt"] if data["entries"] else secrets.token_hex(16)
        found = [words for words in map(_words, filter(None, texts)) if words]
        hashes = sorted({(len(words), _digest(salt, words)) for words in found})
        data["entries"].append({"kind": kind, "id": None if ident is None else str(ident),
                                "at": datetime.now().isoformat(), "salt": salt,
                                "hashes": [list(pair) for pair in hashes]})


def merge(other, path) -> None:
    """Add to the record at `path` what the record at `other` holds and it does not."""
    mine, theirs = read(path), read(other)
    extra = [entry for entry in theirs if entry not in mine]
    if extra:
        write_json_atomic(path, {"version": VERSION, "entries": sorted(mine + extra, key=lambda e: e["at"])})


def matches(entry: dict, text) -> bool:
    """The text is, word for word, one of the forgotten ones."""
    words = _words(text)
    return [len(words), _digest(entry["salt"], words)] in entry["hashes"]


def spans(entry: dict, text: str) -> set:
    """The pieces of `text` that say one of the forgotten texts."""
    tokens = list(_WORD.finditer(text))
    wanted = {tuple(pair) for pair in entry["hashes"]}
    found = set()
    for size in {size for size, _ in wanted}:
        for start in range(len(tokens) - size + 1):
            window = tokens[start:start + size]
            if (size, _digest(entry["salt"], [token[0].casefold() for token in window])) in wanted:
                piece = text[window[0].start():window[-1].end()]
                if len(piece) >= MIN_CHARS:
                    found.add(piece)
    return found
