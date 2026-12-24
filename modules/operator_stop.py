"""Node-wide operator stop latch. Anything present but unreadable counts as stopped."""
import json
import os
from datetime import datetime, timezone

from modules.memory.json_file_store import state_root, write_json_atomic

PREFIX = 'Stopped by operator: '
_UNREADABLE = {'stopped_at': None, 'reason': 'unreadable stop record', 'by': None}


def _path():
    return state_root() / 'operator_stop.json'


def stop(reason: str, by: str = 'operator') -> None:
    write_json_atomic(_path(), {
        'stopped_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'reason': reason, 'by': by})


def resume() -> None:
    _path().unlink(missing_ok=True)


def current() -> dict | None:
    try:
        path = _path()
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            if not os.path.lexists(path):
                return None
            raise
        if isinstance(record, dict) and isinstance(record.get('reason'), str):
            return record
    except (OSError, ValueError, RuntimeError, RecursionError):
        pass
    return dict(_UNREADABLE)


def is_stopped() -> bool:
    return current() is not None


def refusal() -> str | None:
    record = current()
    return None if record is None else f"{PREFIX}{record['reason']}. Nothing was run."
