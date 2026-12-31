"""The project environment, git and what is remembered between runs."""
import json
import os
from pathlib import Path
import re
import sys

from modules.setup.system import Failed

BASE = "requirements.txt"
FEATURES = {"voice": "modules/setup/requirements-voice.txt",
            "browser": "modules/setup/requirements-browser.txt"}
RECORD = "sarah-service.json"
PIP_TIMEOUT = 1800
LOCKED_PYTHONS = ((3, 12), (3, 13), (3, 14))
LOCKED_PLATFORM = "linux x86_64"
PROBE = "import platform, sys; print(*sys.version_info[:2], sys.platform, platform.machine())"


def requirement_files(features) -> list:
    return [BASE, *(FEATURES[name] for name in FEATURES if name in features)]


def lock_of(name) -> str:
    return str(Path(name).with_suffix(".lock"))


def install_source(host, name) -> str:
    """The lock of a list where this version has one, else the list."""
    return lock_of(name) if (host.checkout / lock_of(name)).is_file() else name


def canonical(name) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_pins(text, python) -> dict:
    """{name: version} of the lock lines that apply to this (major, minor) Python."""
    wanted = f'"{python[0]}.{python[1]}"'
    found = re.finditer(r"^([a-z0-9][a-z0-9.-]*)==([^\s;]+)(?: ; ([^\\\n]+))?", text, re.MULTILINE)
    return {line[1]: line[2] for line in found if not line[3] or wanted in line[3]}


def pip(host, *args, what="pip", timeout=PIP_TIMEOUT) -> str:
    return host.must([host.python, "-m", "pip", *args], what, cwd=host.checkout, timeout=timeout)


def ensure(host) -> None:
    """A .venv with pip in it; an existing one is never cleared."""
    if not host.python.exists():
        host.must([sys.executable, "-m", "venv", host.checkout / ".venv"], "Creating .venv", timeout=300)
    if host.run([host.python, "-m", "pip", "--version"], timeout=60)[0]:
        host.must([host.python, "-m", "ensurepip", "--upgrade"], "Adding pip to .venv", timeout=300)


def _need_locked_python(host) -> None:
    code, output = host.run([host.python, "-c", PROBE], timeout=60)
    words = output.split()
    if not code and len(words) == 4 and (int(words[0]), int(words[1])) in LOCKED_PYTHONS \
            and " ".join(words[2:]) == LOCKED_PLATFORM:
        return
    have = f"Python {words[0]}.{words[1]} on {words[2]} {words[3]}" if len(words) == 4 else "this Python"
    versions = ", ".join(f"{major}.{minor}" for major, minor in LOCKED_PYTHONS)
    raise Failed(f"The lock files have no entry for {have}: they cover CPython {versions} on Linux "
                 "x86-64. Nothing was installed. Use one of those, or add it to LOCKED_PYTHONS and "
                 "run scripts/lock_requirements.py.")


def install_requirements(host, features) -> None:
    for name in requirement_files(features):
        lock = lock_of(name)
        if (host.checkout / lock).is_file():
            _need_locked_python(host)
            options, source = ("--require-hashes", "--only-binary", ":all:"), lock
        else:
            host.say(f"This version has no {lock}; installing {name} without hashes.")
            options, source = (), name
        host.say(f"Installing {source} ...")
        pip(host, "install", *options, "-r", source, what=f"pip install -r {source}")


def git(host, *args, timeout=120) -> str:
    return host.must(["git", "--no-optional-locks", "-C", host.checkout, *args],
                     f"git {args[0]}", timeout=timeout).strip()


def git_dir(host) -> Path | None:
    code, output = host.run(["git", "-C", host.checkout, "rev-parse", "--absolute-git-dir"])
    return Path(output.strip()) if not code else None


def head(host) -> str:
    return git(host, "rev-parse", "HEAD")


def load(host) -> dict:
    """Kept in the git directory: per checkout, never a local change, never in her state."""
    folder = git_dir(host)
    if folder is None:
        return {}
    try:
        data = json.loads((folder / RECORD).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Failed(f"{folder / RECORD} cannot be read ({type(e).__name__}). Remove it and try again.")
    return data if isinstance(data, dict) else {}


def save(host, record) -> None:
    folder = git_dir(host)
    if folder is None:
        return
    partial = folder / (RECORD + ".new")
    partial.write_text(json.dumps(record, indent=1), encoding="utf-8")
    os.replace(partial, folder / RECORD)
