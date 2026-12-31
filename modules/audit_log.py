"""One append-only, hash-chained log of permissions, actions and settings (#106).

It holds no arguments, texts, outputs, paths, keys or person ids. The chain shows accidental or
careless changes; someone with full access to the account could rebuild all of it."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import fcntl
import hashlib
import json
import logging
import os
import re
import time

from modules.memory.json_file_store import private_dirs, state_root
from modules.soul.identity_state.identity_state import active_person_id

logger = logging.getLogger("AuditLog")

NAME = "audit.jsonl"
MAX_BYTES = 5 * 1024 * 1024
KEEP_ROTATED = 12
LOCK_WAIT_S = 5.0
_ROTATED = re.compile(r"audit-(\d+)-(\d+)\.jsonl")
_UNSAFE = re.compile(r"[^A-Za-z0-9 _.,:=/+()-]")
_LINE_START = b'{"actor":"'
_FIELDS = {"number": int, "time": str, "actor": str, "event": str, "subject": str,
           "result": str, "previous": str, "hash": str}

# Who is acting when it is not a chat caller: sarah_ctl sets "operator", an unattended round "autonomous".
acting = ContextVar("audit_actor", default=None)


def _actor() -> str:
    if acting.get():
        return acting.get()
    person = active_person_id.get()
    if person is None:
        return "runtime"
    kind = person.split(":", 1)[0]
    return f"chat:{kind if ':' in person and kind.isalpha() else 'person'}"


def _clean(value) -> str:
    return _UNSAFE.sub("?", str(value))[:120]


def is_log(name: str) -> bool:
    return name == NAME or bool(_ROTATED.fullmatch(name))


def _rotated(root) -> list:
    found = [match for path in root.glob("audit-*.jsonl") if (match := _ROTATED.fullmatch(path.name))]
    return [match[0] for match in sorted(found, key=lambda match: int(match[1]))]


def names(root=None) -> list:
    """The log files that exist, oldest first."""
    root = root or state_root()
    return _rotated(root) + ([NAME] if (root / NAME).is_file() else [])


@contextmanager
def locked(root=None):
    """Writers and backups take turns. TimeoutError instead of hanging behind a stuck process."""
    root = root or state_root()
    private_dirs(root)
    fd = os.open(root / "audit.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError("the audit log is locked by another process") from None
                time.sleep(0.02)
        yield root
    finally:
        os.close(fd)


def _encode(record: dict) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


def _digest(record: dict) -> str:
    return hashlib.sha256(_encode({k: v for k, v in record.items() if k != "hash"})).hexdigest()


def _parse(line: bytes) -> dict | None:
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or record.keys() != _FIELDS.keys():
        return None
    return record if all(type(record[key]) is kind for key, kind in _FIELDS.items()) else None


def _tail(path) -> tuple:
    """(last whole record or None, whether the file needs a newline before the next one)."""
    try:
        with open(path, "rb") as stream:
            stream.seek(max(0, stream.seek(0, os.SEEK_END) - 65536))
            data = stream.read()
    except FileNotFoundError:
        return None, False
    records = (_parse(line) for line in reversed(data.split(b"\n")))
    return next(filter(None, records), None), bool(data) and not data.endswith(b"\n")


def _sync_directory(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _rotate(root):
    path = root / NAME
    with open(path, "rb") as stream:
        first = next(filter(None, map(_parse, stream.read().split(b"\n"))), None)
    last = _tail(path)[0]
    if first is None:
        return
    os.rename(path, root / f"audit-{first['number']}-{last['number']}.jsonl")
    for old in _rotated(root)[:-KEEP_ROTATED]:
        (root / old).unlink()
    _sync_directory(root)


def _append(root, fields: dict):
    path = root / NAME
    if path.is_file() and path.stat().st_size >= MAX_BYTES:
        _rotate(root)
    last, torn = _tail(path)
    if last is None and (older := _rotated(root)):
        last = _tail(root / older[-1])[0]
    record = dict(fields, number=last["number"] + 1 if last else 1,
                  previous=last["hash"] if last else "")
    record["hash"] = _digest(record)
    created = not path.exists()
    with open(path, "ab", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        # A half line left by a killed writer is closed off, never rewritten.
        stream.write((b"\n" if torn else b"") + _encode(record) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    if created:
        _sync_directory(root)


def note(event: str, subject: str = "", result: str = "", actor: str = None) -> bool:
    """Add one line. False, with a warning, when it could not be written; never raises."""
    try:
        fields = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
                  "actor": _clean(actor or _actor()), "event": _clean(event),
                  "subject": _clean(subject), "result": _clean(result)}
        with locked() as root:
            _append(root, fields)
    except Exception as e:  # noqa: BLE001 - the action decides what a missing line means
        logger.warning("Could not write the audit line for %s: %s", _clean(event), type(e).__name__)
        return False
    return True


def known_tool(name) -> str:
    """A tool name a model chose is free text: only a real one is written down."""
    from modules.soul.action_proposals.action_proposals import (
        APPROVAL_REQUIRED_TOOLS, ORDINARY_TOOLS, READONLY_TOOLS)
    from modules.tools.tool_registry import registry

    if name in APPROVAL_REQUIRED_TOOLS | ORDINARY_TOOLS | READONLY_TOOLS or registry.get_tool(name):
        return name
    return "unregistered"


def _lines(root):
    """(file, line number, bytes, ends with a newline) over all kept files."""
    for name in names(root):
        with open(root / name, "rb") as stream:
            for number, line in enumerate(stream, 1):
                yield name, number, line.removesuffix(b"\n"), line.endswith(b"\n")


def records(root=None):
    for _, _, line, _ in _lines(root or state_root()):
        if record := _parse(line):
            yield record


def _link_problem(record, line, last, complete_history) -> str | None:
    if line != _encode(record) or record["hash"] != _digest(record):
        return "changed"
    if last is None:
        if record["number"] == 1:
            return "changed" if record["previous"] else None
        return "lines are missing before it" if complete_history else None
    if record["number"] != last["number"] + 1 or record["previous"] != last["hash"]:
        return "a line is missing or out of order here"
    return None


def verify(root=None) -> tuple:
    """(first problem or None, half-written lines, whole lines checked)."""
    root = root or state_root()
    complete = len(_rotated(root)) < KEEP_ROTATED
    last, count, broken = None, 0, []
    for name, number, line, ended in _lines(root):
        record = _parse(line)
        where = f"{name} line {number}"
        if record is None:
            if not line or not (line.startswith(_LINE_START) or _LINE_START.startswith(line)):
                return f"{where}: changed", [], count
            broken.append((where, ended))
            continue
        if problem := _link_problem(record, line, last, complete):
            if broken and problem != "changed":
                return f"{broken[0][0]}: changed", [], count
            return f"{where}: {problem}", [], count
        last, count = record, count + 1
    # Only an unfinished write lacks its newline at the very end.
    if broken and broken[-1][1] and (tail := _last_line(root)) and _parse(tail) is None:
        return f"{broken[-1][0]}: changed", [], count
    return None, [where for where, _ in broken], count


def _last_line(root) -> bytes | None:
    line = None
    for _, _, line, _ in _lines(root):
        pass
    return line


def note_route() -> None:
    """One line when the configured model route differs from the last one recorded."""
    try:
        from modules.llmClient import LLMClient

        client = LLMClient.from_node_config()
        model = str(client.model)
        if model.startswith(("/", "~", ".")):
            model = os.path.basename(model)
        route = _clean(f"{client.api_type}:{model}")
        seen = [r["result"] for r in records() if r["event"] == "model.route"]
        if not seen or seen[-1] != route:
            note("model.route", "model_route", route, "runtime")
    except Exception as e:  # noqa: BLE001 - a record, never a reason to stop
        logger.warning("Could not record the model route: %s", type(e).__name__)
