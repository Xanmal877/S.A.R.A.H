"""Counts model requests per local day in the state root (#101). Numbers only, never text."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
import fcntl
import json
import logging
import os
import time

from modules.memory.json_file_store import private_dirs, state_root, write_json_atomic

logger = logging.getLogger("Usage")

FILE = "usage.json"
KEEP_DAYS = 60
FIELDS = ("requests", "input_tokens", "output_tokens", "estimated_input_tokens", "seconds")
LOCK_WAIT_S = 1.0
MAX_COUNT = 10 ** 12

_purpose = ContextVar("usage_purpose", default=None)
_call = ContextVar("usage_call", default=None)
_default_purpose = "other"


def set_default_purpose(name: str) -> None:
    """For a process that only ever does one thing, like the Discord bot."""
    global _default_purpose
    _default_purpose = name


def current_purpose() -> str:
    return _purpose.get() or _default_purpose


@contextmanager
def purpose(name: str):
    token = _purpose.set(name)
    try:
        yield
    finally:
        _purpose.reset(token)


class Call:
    def __init__(self, client, prompt: str, name: str = None):
        self.route = f"{client.api_type}:{client.route}"
        self.model = client.model.strip().replace("|", "/")
        self.purpose = name or current_purpose()
        self.estimate = len(prompt) // 4
        self.input_tokens = self.output_tokens = 0

    @property
    def key(self) -> str:
        return f"{self.route}|{self.model}|{self.purpose}"


def _number(value) -> bool:
    return type(value) in (int, float) and 0 <= value < MAX_COUNT


def note_tokens(counts, input_field: str, output_field: str) -> None:
    """What the server says the running request cost; anything strange counts as nothing."""
    call = _call.get()
    if call is None or not isinstance(counts, dict):
        return
    for attribute, field in (("input_tokens", input_field), ("output_tokens", output_field)):
        value = counts.get(field)
        if type(value) is int and _number(value):
            setattr(call, attribute, value)


def _clean_entry(entry) -> dict:
    entry = entry if isinstance(entry, dict) else {}
    clean = {field: entry[field] if _number(entry.get(field)) else 0 for field in FIELDS}
    failures = entry.get("failures")
    clean["failures"] = {kind: count for kind, count in failures.items()
                         if _number(count)} if isinstance(failures, dict) else {}
    return clean


def _clean(data) -> dict:
    days = data.get("days") if isinstance(data, dict) else None
    days = days if isinstance(days, dict) else {}
    return {"days": {day: {key: _clean_entry(entry) for key, entry in rows.items()}
                     for day, rows in days.items() if isinstance(rows, dict)}}


def _load(path):
    """The saved object, {} when there is none, None when the file is broken."""
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def read() -> dict:
    try:
        return _clean(_load(state_root() / FILE))
    except OSError:
        return _clean({})


@contextmanager
def _locked(path):
    """Like locked_json, but gives up: a stuck writer must not hold back a reply."""
    private_dirs(path.parent)
    fd = os.open(f"{path}.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.01)
        yield
    finally:
        os.close(fd)


@contextmanager
def _edit():
    path = state_root() / FILE
    with _locked(path):
        data = _load(path)
        if data is None:
            os.replace(path, f"{path}.unreadable-{time.time_ns()}")
            logger.warning("The usage file was unreadable; it was set aside")
        data = _clean(data)
        yield data
        write_json_atomic(path, data)


def _entry(data: dict, call: Call) -> dict:
    today = date.today()
    oldest = (today - timedelta(days=KEEP_DAYS - 1)).isoformat()
    for day in [day for day in data["days"] if day < oldest]:
        del data["days"][day]
    return data["days"].setdefault(today.isoformat(), {}).setdefault(call.key, _clean_entry({}))


def _begin(call: Call) -> None:
    try:
        with _edit() as data:
            entry = _entry(data, call)
            entry["requests"] += 1
            entry["estimated_input_tokens"] += call.estimate
    except OSError as e:
        logger.warning("Could not count a model request: %s", type(e).__name__)


def _finish(call: Call, kind: str | None, seconds: float) -> None:
    try:
        with _edit() as data:
            entry = _entry(data, call)
            entry["input_tokens"] += call.input_tokens
            entry["output_tokens"] += call.output_tokens
            entry["seconds"] = round(entry["seconds"] + seconds, 2)
            if kind:
                entry["failures"][kind] = entry["failures"].get(kind, 0) + 1
    except OSError as e:
        logger.warning("Could not record a model request: %s", type(e).__name__)


def metered(call: Call, send, kind_of) -> str:
    """Run one request and count it; `kind_of` names the failure a reply stands for."""
    _begin(call)
    token, started, kind = _call.set(call), time.monotonic(), "other"
    try:
        reply = send()
        kind = kind_of(reply)
        return reply
    finally:
        _call.reset(token)
        _finish(call, kind, time.monotonic() - started)
