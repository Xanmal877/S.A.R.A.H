"""Luna's sign-in, asked of the Hermes installed on this machine (#92). Owner, 2026-12-30:
"No, use Hermes." Hermes renews it; here it lives in memory only and Hermes's files are
never read or written directly."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

RENEW_BEFORE_S = 300
RENEW_AGAIN_S = 600
_MARK = "SARAH-SIGN-IN "
# Runs in Hermes's own Python. Importing Hermes may print notices, hence the marked line.
_ASK = f"""
import json, sys
sys.path.insert(0, sys.argv[1])
import hermes_bootstrap
from hermes_cli.auth_codex import resolve_codex_runtime_credentials
found = resolve_codex_runtime_credentials(read_only=sys.argv[2] == "look", force_refresh=sys.argv[2] == "renew")
print("\\n{_MARK}" + json.dumps({{"token": found.get("api_key"), "url": found.get("base_url")}}))
"""

_lock = threading.Lock()
_held = None
_refused = None
_renewed_at = None


def _install() -> Path | None:
    """HERMES_HOME may name a profile, which holds no program; then the default install is used."""
    for home in (os.environ.get("HERMES_HOME"), os.path.expanduser("~/.hermes")):
        if home and (Path(home, "hermes-agent", ".hermes", "bin", "hermes")).is_file():
            return Path(home, "hermes-agent")
    return None


def _run(command) -> str:
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, timeout=45, check=True, cwd="/").stdout


def ask(url: str, *, look: bool = False, renew: bool = False) -> str | None:
    """Hermes's current OpenAI token, if it is meant for `url`. `look` never renews it, `renew` always does."""
    root = _install()
    if root is None:
        return None
    try:
        python = json.loads(_run([str(root / ".hermes/bin/hermes"), "--print-runtime-command"]))[0]
        output = _run([python, "-I", "-c", _ASK, str(root), "look" if look else "renew" if renew else "use"])
        line = next(row for row in reversed(output.splitlines()) if row.startswith(_MARK))
        found = json.loads(line[len(_MARK):])
        token = found["token"]
    except (OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError, StopIteration):
        return None
    return token if found["url"] == url and isinstance(token, str) and token.count(".") == 2 else None


def token(url: str, expiry_of) -> str | None:
    """The held token while it lasts, otherwise a fresh one from Hermes."""
    global _held
    with _lock:
        expires = expiry_of(_held) if _held else None
        if expires is None or expires - time.time() < RENEW_BEFORE_S:
            _held = ask(url)
            if _held and _held == _refused:
                _held = _renewed(url)
        return _held


def _renewed(url: str) -> str | None:
    """OpenAI may end a token before its own date; Hermes only sees the date, so it is told."""
    global _renewed_at
    if _renewed_at is not None and time.monotonic() - _renewed_at < RENEW_AGAIN_S:
        return None
    _renewed_at = time.monotonic()
    fresh = ask(url, renew=True)
    return fresh if fresh != _refused else None


def refused(token_used) -> None:
    """OpenAI turned this token down: ask Hermes again next time."""
    global _held, _refused
    with _lock:
        _refused = token_used
        if _held == token_used:
            _held = None
