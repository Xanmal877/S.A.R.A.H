from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import NamedTuple

from modules import watchdog
from modules.hive import config
from modules.memory.json_file_store import state_root

LEVELS = ("problem", "warning", "note", "ok")


class Finding(NamedTuple):
    level: str
    text: str
    fix: str = ""


def ok(text):
    return Finding("ok", text)


def note(text, fix=""):
    return Finding("note", text, fix)


def warning(text, fix=""):
    return Finding("warning", text, fix)


def problem(text, fix=""):
    return Finding("problem", text, fix)


@dataclass
class Env:
    root: Path = field(default_factory=state_root)
    sarah_home: Path = field(default_factory=lambda: Path(config.SARAH_HOME))
    checkout: Path = field(default_factory=lambda: Path(__file__).resolve().parents[2])
    proc: Path = Path("/proc")
    user_home: Path = field(default_factory=lambda: Path(os.path.expanduser("~")))
    heartbeat: str = field(default_factory=lambda: os.path.expanduser(watchdog.DEFAULT_HEARTBEAT_PATH))
    live: bool = False

    @property
    def roots(self) -> list:
        found = [self.root]
        if self.sarah_home.resolve() != self.root:
            found.append(self.sarah_home)
        return [path for path in found if os.path.lexists(path)]

    def shown(self, path) -> str:
        if Path(path).is_relative_to(self.user_home):
            return "~/" + Path(path).relative_to(self.user_home).as_posix()
        return str(path)


def plain_name(name) -> str:
    """A key or process name that is safe to repeat; anything else may be a pasted secret."""
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_. -]{0,31}", name) else "(oddly named)"
