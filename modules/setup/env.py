"""The project environment, git and what is remembered between runs."""
import json
import os
from pathlib import Path
import sys

from modules.setup.system import Failed

BASE = "requirements.txt"
FEATURES = {"voice": "modules/setup/requirements-voice.txt",
            "browser": "modules/setup/requirements-browser.txt"}
RECORD = "sarah-service.json"
PIP_TIMEOUT = 1800


def requirement_files(features) -> list:
    return [BASE, *(FEATURES[name] for name in FEATURES if name in features)]


def pip(host, *args, what="pip", timeout=PIP_TIMEOUT) -> str:
    return host.must([host.python, "-m", "pip", *args], what, cwd=host.checkout, timeout=timeout)


def ensure(host) -> None:
    """A .venv with pip in it; an existing one is never cleared."""
    if not host.python.exists():
        host.must([sys.executable, "-m", "venv", host.checkout / ".venv"], "Creating .venv", timeout=300)
    if host.run([host.python, "-m", "pip", "--version"], timeout=60)[0]:
        host.must([host.python, "-m", "ensurepip", "--upgrade"], "Adding pip to .venv", timeout=300)


def install_requirements(host, features) -> None:
    for name in requirement_files(features):
        host.say(f"Installing {name} ...")
        pip(host, "install", "-r", name, what=f"pip install -r {name}")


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
