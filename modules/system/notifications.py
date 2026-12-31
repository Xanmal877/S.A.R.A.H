"""Desktop notifications. While it is quiet (#97) they are held and delivered
as one summary afterwards. A caller is taken to be a model unless the runtime
or an operator command says otherwise, so asking for `critical` wakes nobody."""
import html
import logging
import os
import shutil
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime

from modules import operator_stop, quiet_hours
from modules.memory.json_file_store import _read_json, locked_json, state_root, write_json_atomic
from modules.redaction import redact

logger = logging.getLogger("Notifications")

_VALID_URGENCY = ("low", "normal", "critical")
SENT = "Notification sent."
HELD = "Held: it is quiet time. It will be delivered in one summary when that ends."
MAX_HELD = 20
RETRY_S = 60.0
_RUNTIME, _OPERATOR = "runtime", "operator"
_caller = ContextVar("notification_caller", default=None)
_retry_at = 0.0


@contextmanager
def _as(caller):
    token = _caller.set(caller)
    try:
        yield
    finally:
        _caller.reset(token)


def from_runtime():
    """For notices the runtime raises itself: `critical` ones pass while quiet."""
    return _as(_RUNTIME)


def from_operator():
    """For what an operator command says: passes while quiet."""
    return _as(_OPERATOR)


def _held_path():
    return state_root() / "held_notifications.json"


def _empty():
    return {"version": 1, "held": [], "dropped": 0}


def _load_held(path):
    """Call under the lock. An unreadable queue is set aside, not overwritten."""
    try:
        saved = _read_json(path, _empty())
        if all(isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("at", "title", "message"))
               for e in saved["held"]):
            return saved
    except ValueError as e:
        logger.warning("Held notifications are unreadable: %s", e)
    aside = f"{path}.unreadable-{time.strftime('%Y%m%dT%H%M%S')}"
    os.rename(path, aside)
    note = {"at": datetime.now().isoformat(timespec="minutes"), "title": "Held notices",
            "message": f"earlier ones could not be read; the file was kept as {aside}"}
    return {**_empty(), "held": [note]}


def _passes(urgency) -> bool:
    caller = _caller.get()
    return caller == _OPERATOR or (caller == _RUNTIME and quiet_hours.passes(urgency))


def _hold(title, message):
    entry = {"at": datetime.now().isoformat(timespec="minutes"),
             "title": redact(str(title))[:100], "message": redact(str(message))[:300]}
    if mode := quiet_hours.mode():
        entry["mode"] = mode
    with locked_json(_held_path()) as path:
        saved = _load_held(path)
        held = saved["held"] + [entry]
        write_json_atomic(path, {"version": 1, "held": held[-MAX_HELD:],
                                 "dropped": saved["dropped"] + max(0, len(held) - MAX_HELD)})


def erase_held(quoted) -> int:
    """Operator forgot a memory: drop the held notices that quote it."""
    if not holding():
        return 0
    with locked_json(_held_path()) as path:
        saved = _load_held(path)
        kept = [e for e in saved["held"] if not (quoted(e["title"]) or quoted(e["message"]))]
        write_json_atomic(path, {**saved, "held": kept})
    return len(saved["held"]) - len(kept)


def _deliver(title, message, urgency):
    try:
        silent = [] if quiet_hours.sound_allowed() else ["-h", "boolean:suppress-sound:true"]
        result = subprocess.run(
            ["notify-send", "-u", urgency, "-a", "S.A.R.A.H.", *silent, "--", title, html.escape(message, quote=False)],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode != 0:
            return f"Error sending notification: {result.stderr.strip()}"
        return SENT
    except Exception as e:
        logger.error(f"Notification failed: {e}")
        return f"Error sending notification: {e}"


def send_notification(title: str, message: str = "", urgency: str = "normal"):
    if not shutil.which("notify-send"):
        return "Error: notify-send not available."
    if urgency not in _VALID_URGENCY:
        urgency = "normal"
    if not _passes(urgency) and quiet_hours.quiet():
        try:
            _hold(title, message)
        except (OSError, ValueError) as e:
            logger.warning("Could not hold a notification: %s", e)
            return f"Error: it is quiet time and the notification could not be held: {e}"
        return HELD
    return _deliver(title, message, urgency)


def holding() -> bool:
    return _held_path().exists()


def _summary(saved):
    held, dropped = saved["held"], saved["dropped"]
    lines = [f"{entry['at'][11:]} {entry['title']}: {entry['message']}" for entry in held]
    if dropped:
        lines.append(f"{dropped} older one(s) were not kept.")
    last = next((e["mode"] for e in reversed(held) if e.get("mode") in tuple(quiet_hours.MODES)), "focus")
    wording = quiet_hours.MODES[last]["summary"]
    return f"S.A.R.A.H.: {len(held)} notice(s) held {wording}", "\n".join(lines)


def deliver_held() -> bool:
    """One summary of what was held, once it is no longer quiet; True when delivered.
    A failed delivery keeps the queue and is tried again after RETRY_S."""
    global _retry_at
    if (not holding() or time.monotonic() < _retry_at or operator_stop.is_stopped()
            or quiet_hours.quiet() or not shutil.which("notify-send")):
        return False
    try:
        with locked_json(_held_path()) as path:
            saved = _load_held(path)
            if saved["held"] and _deliver(*_summary(saved), "normal") != SENT:
                _retry_at = time.monotonic() + RETRY_S
                return False
            path.unlink(missing_ok=True)
    except (OSError, KeyError, TypeError) as e:
        _retry_at = time.monotonic() + RETRY_S
        logger.warning("Held notifications could not be delivered: %s", e)
        return False
    return True
