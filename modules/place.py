"""Where this computer is, in the owner's words (AUTO-04). Only `sarah_ctl.py place` writes it.
It is never read from a network, an address or a time zone; unset is "not known"."""
from datetime import date, datetime

from modules import audit_log
from modules.memory.json_file_store import _read_json, locked_json, state_root, write_json_atomic
from modules.observation import UNKNOWN, Observation

SOURCE = "he said so"
LIMIT = 100


def _path():
    return state_root() / "place.json"


def record() -> Observation:
    try:
        saved = _read_json(_path(), {})
        said = datetime.fromisoformat(saved["date"])
        place = saved["place"] if isinstance(saved["place"], str) else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        place, said = None, datetime.now()
    return Observation("place", place, SOURCE, said, float("inf"), 1.0 if place else 0.0)


def answer() -> dict:
    found = record()
    if found.value is None:
        return {"place": UNKNOWN}
    return {"place": found.text(datetime.now()), "source": found.source, "said_on": f"{found.at:%Y-%m-%d}"}


def set_place(text: str) -> str:
    place = " ".join(text.split())
    if not place or len(place) > LIMIT or not place.isprintable():
        raise ValueError(f"a place is 1 to {LIMIT} printable characters")
    with locked_json(_path()) as path:
        write_json_atomic(path, {"version": 1, "place": place, "source": SOURCE,
                                 "date": date.today().isoformat()})
    audit_log.note("setting.changed", "place", actor="operator")
    return place


def clear() -> bool:
    """False when none was set. An unreadable file goes too."""
    if not _path().exists():
        return False
    with locked_json(_path()) as path:
        path.unlink(missing_ok=True)
    audit_log.note("setting.changed", "place", "cleared", "operator")
    return True


def erase_quoting(quoted) -> None:
    """Operator forgot a memory: a place that quotes it goes with it."""
    place = record().value
    if place is not None and quoted(place):
        clear()
