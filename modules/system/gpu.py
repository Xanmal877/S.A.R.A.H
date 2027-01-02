"""Free memory, and whether he is playing: nvidia-smi and /proc, nothing else (#189)."""
import json
import os
from pathlib import Path
import subprocess

LAUNCHERS = tuple(json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))["launchers"])
PROC = "/proc"
SMI = ("nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits")
TIMEOUT_S = 3
# Her own desktop body is a Godot project; it is not a game of his.
AVATAR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))), "avatar")


def free_mb() -> int | None:
    """Free memory of the card with the most, None when it cannot be read."""
    try:
        done = subprocess.run(SMI, capture_output=True, text=True, timeout=TIMEOUT_S, check=True)
        return max(map(int, done.stdout.split()), default=None)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def ram_free_mb() -> int | None:
    try:
        with open(os.path.join(PROC, "meminfo"), encoding="ascii") as stream:
            return next(int(line.split()[1]) // 1024 for line in stream if line.startswith("MemAvailable:"))
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def _link(path: str) -> str:
    try:
        return os.readlink(path)
    except OSError:
        return ""


def _hers(folder: str, argv: list) -> bool:
    cwd = _link(os.path.join(folder, "cwd"))
    paths = (os.path.realpath(os.path.join(cwd, word)) for word in (*argv[1:], "."))
    return any(path == AVATAR or path.startswith(AVATAR + os.sep) for path in paths)


def _is_game(folder: str, names: set) -> bool:
    try:
        with open(os.path.join(folder, "cmdline"), "rb") as stream:
            argv = stream.read().decode("utf-8", "replace").split("\0")
        with open(os.path.join(folder, "comm"), encoding="utf-8", errors="replace") as stream:
            comm = stream.read().strip()
    except OSError:
        return False
    # Proton games name their program the Windows way.
    programs = [word.replace("\\", "/").lower() for word in (_link(os.path.join(folder, "exe")), argv[0])]
    called = {comm.lower(), *(os.path.basename(program) for program in programs)}
    if called & names or "SteamLaunch" in argv or any("/steamapps/common/" in program for program in programs):
        return True
    if any(name.startswith("gamescope") for name in called):
        return True
    if any(name.startswith(LAUNCHERS) for name in called):
        return False
    return any(name.startswith("godot") for name in called) and not _hers(folder, argv)


def game_running(yield_to=()) -> bool | None:
    """Started by Steam or from its library, gamescope, Godot, or a name he listed."""
    try:
        processes = [name for name in os.listdir(PROC) if name.isdigit()]
    except OSError:
        return None
    names = {name.lower() for name in yield_to if isinstance(name, str)}
    return any(_is_game(os.path.join(PROC, process), names) for process in processes)
