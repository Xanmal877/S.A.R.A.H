"""When the daily briefing is wanted and what was already sent, one briefing.json per character.

Both features are off until the operator turns them on."""
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from pathlib import Path
import re

from modules.memory.json_file_store import _read_json, locked_json, state_dir, write_json_atomic
from modules.system import notifications

LATE_S = 4 * 3600
MAX_TRIES = 3
KEEP_DAYS = 7
_CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def path_for(character) -> Path:
    return Path(state_dir(character)) / "briefing.json"


def _empty():
    return {"version": 1, "at": "", "days": list(range(7)), "reminders": False, "sent": {}}


def _is_claim(row) -> bool:
    return (isinstance(row, dict) and isinstance(row.get("day"), str)
            and type(row.get("tries")) is int and type(row.get("done")) is bool)


def load(character) -> dict:
    """The saved settings, changing nothing; ValueError or OSError when they cannot be trusted."""
    data = _read_json(path_for(character), _empty())
    if not ((data["at"] == "" or _CLOCK.fullmatch(data["at"]))
            and all(type(day) is int and 0 <= day < 7 for day in data["days"])
            and all(map(_is_claim, data["sent"].values()))):
        raise ValueError("malformed briefing settings")
    return data


@contextmanager
def _editing(character, reset=False):
    """`reset`: an operator command replaces an unreadable file; the daemon never does."""
    with locked_json(path_for(character)) as path:
        try:
            data = load(character)
        except ValueError:
            if not reset:
                raise
            data = _empty()
        yield data
        write_json_atomic(path, data)


def set_briefing(character, at: str, days=None) -> None:
    with _editing(character, reset=True) as data:
        data["at"] = at
        data["days"] = list(range(7)) if days is None else days


def set_reminders(character, on: bool) -> None:
    with _editing(character, reset=True) as data:
        data["reminders"] = on


def moment(day, clock: str) -> float:
    """The local wall-clock time as an instant. A skipped hour moves on, a repeated one counts once."""
    return datetime.combine(day, time.fromisoformat(clock)).timestamp()


def in_window(at: float, now: datetime) -> bool:
    return 0 <= now.timestamp() - at <= LATE_S


def _claim(character, key, now) -> bool:
    with _editing(character) as data:
        row = data["sent"].get(key, {"tries": 0, "done": False})
        if row["done"] or row["tries"] >= MAX_TRIES:
            return False
        oldest = (now.date() - timedelta(days=KEEP_DAYS)).isoformat()
        data["sent"] = {name: old for name, old in data["sent"].items() if old["day"] >= oldest}
        data["sent"][key] = {"day": now.date().isoformat(), "tries": row["tries"] + 1, "done": True}
    return True


def _release(character, key) -> None:
    with _editing(character) as data:
        if key in data["sent"]:
            data["sent"][key]["done"] = False


def send_once(character, key, now, send, title, message) -> None:
    """Claim under the lock, then send `message()`: no other process sends the same one."""
    row = load(character)["sent"].get(key, {})
    # Read first, so the minutes after a delivery do not rewrite the file.
    if row.get("done") or row.get("tries", 0) >= MAX_TRIES or not _claim(character, key, now):
        return
    if send(title, message()) not in (notifications.SENT, notifications.HELD):
        _release(character, key)
