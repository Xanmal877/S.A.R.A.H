"""The one place that reaches the system, so tests can replace it."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import time
from typing import Callable

from modules import watchdog


class Failed(Exception):
    """A step could not be done; the message is for the operator."""


def run(argv, *, cwd=None, timeout=60) -> tuple[int, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8"}
    try:
        done = subprocess.run([str(part) for part in argv], cwd=cwd, env=env, timeout=timeout,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace")
    except FileNotFoundError:
        return 127, f"{argv[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, f"no answer after {timeout} s"
    return done.returncode, done.stdout


def _ask(question) -> str:
    try:
        return input(question)
    except EOFError:
        return ""


@dataclass
class Host:
    checkout: Path = field(default_factory=lambda: Path(__file__).resolve().parents[2])
    user_home: Path = field(default_factory=lambda: Path(os.path.expanduser("~")))
    run: Callable = run
    ask: Callable = _ask
    say: Callable = print
    sleep: Callable = time.sleep
    boottime: Callable = lambda: time.clock_gettime(time.CLOCK_BOOTTIME)
    proc: Path = Path("/proc")

    @property
    def python(self) -> Path:
        return self.checkout / ".venv/bin/python"

    @property
    def sarah_home(self) -> Path:
        return self.user_home / ".sarah"

    def heartbeat(self):
        return watchdog.heartbeat_snapshot(str(self.sarah_home / "heartbeat.json"))

    def must(self, argv, what, **options) -> str:
        code, output = self.run(argv, **options)
        if code:
            tail = "\n".join(output.strip().splitlines()[-12:])
            raise Failed(f"{what} failed (exit {code}):\n{tail}")
        return output

    def confirmed(self, plan, yes) -> bool:
        self.say("Plan:")
        for line in plan:
            self.say(f"  - {line}")
        if yes or self.ask('Type "yes" to go on: ').strip() == "yes":
            return True
        self.say("Nothing was changed.")
        return False
