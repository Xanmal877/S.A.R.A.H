"""The first open lines of a project's TODO, ROADMAP or HANDOFF file."""
import os
import re

from modules.files import search
from modules.redaction import redact

FILES = ("todo", "roadmap", "handoff")
SUFFIXES = ("", ".md", ".txt")
MAX_LINES = 5
MAX_CHARS = 400

_DONE = re.compile(r"^([-*+]|\d+[.)])?\s*(\[[xX]\]|~~|✅)")
_NOT_TEXT = re.compile(r"^(#|<!--|```|\||[-=*_]{3,}$)")
_UNCHECKED = re.compile(r"^([-*+]|\d+[.)])\s*\[ \]")


def clean(text: str, limit: int) -> str:
    """One bounded, redacted line of text that somebody else wrote."""
    line = search.shown(" ".join(redact(text).split()))
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _open_lines(text: str) -> list:
    lines = [line.strip() for line in redact(text).splitlines()]
    kept = [line for line in lines if line and not _DONE.match(line) and not _NOT_TEXT.match(line)]
    chosen = [line for line in kept if _UNCHECKED.match(line)] or kept
    picked, room = [], MAX_CHARS
    for line in chosen[:MAX_LINES]:
        if room <= 1:
            break
        picked.append(clean(line, room))
        room -= len(picked[-1])
    return picked


def _candidates(names: list):
    for stem in FILES:
        for suffix in SUFFIXES:
            yield from (name for name in names if name.casefold() == stem + suffix)


def read(path):
    """(file name, lines), or ("", []). Opened like every shared file."""
    try:
        with search._open_dir(path) as fd:
            for name in _candidates(sorted(os.listdir(fd))):
                loaded = search._load(fd, name)
                lines = _open_lines(loaded[0]) if loaded else []
                if lines:
                    return name, lines
    except OSError:
        pass
    return "", []
