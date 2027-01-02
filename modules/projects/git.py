"""git on a repository nobody vouches for: fixed argv, no shell, no user or system
config, and every way its own config could start a program switched off."""
import os
import subprocess
import time

CALL_SECONDS = 5.0
TOTAL_SECONDS = 20.0

ENV = {
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_ATTR_NOSYSTEM": "1",
    # Empty: no transport at all, whatever a protocol.<name>.allow in the repository says.
    "GIT_ALLOW_PROTOCOL": "",
    "GIT_NO_LAZY_FETCH": "1",
    "LC_ALL": "C",
}
SETTINGS = ("core.fsmonitor=false", "core.hooksPath=/dev/null", "core.pager=cat",
            "protocol.allow=never", "log.showSignature=false")
FIXED = ["git", "--no-pager", *(part for setting in SETTINGS for part in ("-c", setting))]


FILTER_NAMES = ("config", "--null", "--name-only", "--list")


def without_filters(listed: str) -> dict:
    """The environment that blanks every filter `listed` (FILTER_NAMES' answer) defines."""
    names = sorted({key[len("filter."):].rsplit(".", 1)[0] for key in listed.split("\0")
                    if key.startswith("filter.") and key.count(".") >= 2})
    settings = [(f"filter.{name}.{variable}", value) for name in names
                for variable, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))]
    env = {"GIT_CONFIG_COUNT": str(len(settings))} if settings else {}
    for number, (key, value) in enumerate(settings):
        env[f"GIT_CONFIG_KEY_{number}"], env[f"GIT_CONFIG_VALUE_{number}"] = key, value
    return env


class GitFailed(Exception):
    """The message is ours, never git's: its errors can quote the repository."""


class OutOfTime(GitFailed):
    pass


class Git:
    """One repository; `deadline` is shared by every repository of one overview."""

    def __init__(self, path, deadline: float):
        self.path = path
        self.deadline = deadline
        self.env = {**ENV, "PATH": os.environ.get("PATH", os.defpath),
                    # Never search upwards, never follow a core.worktree elsewhere.
                    "GIT_CEILING_DIRECTORIES": str(path.parent), "GIT_WORK_TREE": str(path)}

    def run(self, *args, ok=(0,)) -> str:
        left = min(CALL_SECONDS, self.deadline - time.monotonic())
        if left <= 0:
            raise OutOfTime("not read: out of time")
        try:
            done = subprocess.run(
                [*FIXED, "-C", str(self.path), *args], env=self.env, stdin=subprocess.DEVNULL,
                capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=left)
        except subprocess.TimeoutExpired:
            raise OutOfTime("not read: git took too long") from None
        except OSError:
            raise GitFailed("git could not be started") from None
        if done.returncode not in ok:
            raise GitFailed("git refuses it: it belongs to another user"
                            if "dubious ownership" in done.stderr else "git could not read it")
        return done.stdout

    def disable_filters(self) -> bool:
        """Blank every filter the repository defines, so comparing files runs none.
        True if there were any: changed counts are then taken without them."""
        settings = without_filters(self.run(*FILTER_NAMES))
        self.env.update(settings)
        return bool(settings)
