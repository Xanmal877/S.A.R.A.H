"""Operator consent for screen capture (#14). The screen is captured only while
a grant lasts. Only `sarah_ctl.py screen` creates or ends one; no model tool
can. No grant, an expired one or an unreadable file means no capture."""
import json
import logging
from datetime import datetime, timedelta

from modules import audit_log
from modules.memory.json_file_store import state_root, write_json_atomic

logger = logging.getLogger("ScreenGrant")

DEFAULT_HOURS = 8
MAX_HOURS = 24


def _path():
    return state_root() / "screen_grant.json"


def expires_at():
    """When the current grant ends, or None when there is none to trust."""
    try:
        return datetime.fromisoformat(json.loads(_path().read_text(encoding="utf-8"))["expires_at"])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("Unreadable screen grant: nothing is captured")
        return None


def _tell(text):
    from modules.system.notifications import from_operator, send_notification
    with from_operator():  # consent messages are never held for quiet time (#97)
        result = send_notification("S.A.R.A.H. screen", text)
    if result != "Notification sent.":
        logger.info("Screen grant notice not shown: %s", result)


def grant(hours=DEFAULT_HOURS):
    if not isinstance(hours, int) or not 1 <= hours <= MAX_HOURS:
        raise ValueError(f"a grant lasts 1 to {MAX_HOURS} hours")
    now = datetime.now()
    until = now + timedelta(hours=hours)
    write_json_atomic(_path(), {"granted_at": now.isoformat(timespec="seconds"),
                                "expires_at": until.isoformat(timespec="seconds"), "by": "operator"})
    audit_log.note("screen.granted", "screen", f"{hours}h", "operator")
    _tell(f"Sarah may look at your screen until {until:%H:%M}. To stop: sarah_ctl.py screen revoke")
    return until


def end(reason):
    """Remove the grant; False when there was none."""
    try:
        _path().unlink()
    except FileNotFoundError:
        return False
    expired = reason == "the grant expired"
    audit_log.note("screen.revoked", "screen", "expired" if expired else "revoked",
                   "runtime" if expired else "operator")
    _tell(f"Sarah no longer looks at your screen ({reason}).")
    return True


def active(now=None):
    """Whether capture may run now. An expired grant is ended, with a notice."""
    until = expires_at()
    if until is None:
        return False
    if (now or datetime.now()) < until:
        return True
    end("the grant expired")
    return False
