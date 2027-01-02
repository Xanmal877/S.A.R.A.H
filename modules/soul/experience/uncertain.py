"""An action that timed out, was cut off or whose process died: look before anything else (#196).

One read-only question for the tool that ran. It never runs anything and never asks a model."""
import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from modules.soul.experience import postconditions
from modules.soul.experience.outcome_interpreter import interpret_outcome
from modules.watchdog import _process_identity

HAPPENED, DID_NOT, UNKNOWN = "happened", "did_not", "cannot_tell"
LINES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))


def cut_off(result) -> bool:
    """A tool's own word that its program was stopped before it finished."""
    return isinstance(result, str) and (result.startswith("Error (code -")
                                        or result.startswith("Error:") and result.endswith(" timed out."))


def _program(tool, args, since):
    with ThreadPoolExecutor(1) as apart:  # the caller may be inside an event loop
        verdict = apart.submit(asyncio.run, postconditions.check(tool, args)).result()
    if verdict == postconditions.CONTRADICTED:
        return DID_NOT
    # Running before and running after look the same: a restart is not shown by that.
    return HAPPENED if verdict == postconditions.CONFIRMED and not tool.startswith("restart_") else UNKNOWN


def _undo(row, holds):
    if row is None or not holds(row):
        return UNKNOWN
    return HAPPENED if row.get("undone") else DID_NOT


def _file(tool, args, since):
    from modules.files import changes, hands  # the file tools reach this module through the proposals

    kind = postconditions.FILE_CHANGES[tool]
    if kind is None:
        return _undo(changes.find(args.get("number")), hands.holds)
    since = since.astimezone().replace(microsecond=0)
    name = (args.get("name") or Path(str(args.get("path")).rstrip("/")).name).casefold()
    row = next((row for row in reversed(changes.rows()) if row["what"] == kind
                and datetime.fromisoformat(row["at"]) >= since
                and Path(row["from"] or row["to"]).name.casefold() == name), None)
    if row is None:  # a row is written before the disk is touched
        return DID_NOT
    if row.get("undone"):
        return UNKNOWN
    if hands.holds(row):
        return HAPPENED
    untouched = not os.path.lexists(row["to"]) and (not row["from"] or hands.digest_at(row["from"]) == row["hash"])
    return DID_NOT if untouched else UNKNOWN


def _job(tool, args, since):
    from modules.workers import store

    made = [job for job in store.jobs() if job["created"] >= since.timestamp()
            and (job["worker"], job["task"]) == (args.get("worker"), args.get("task", ""))]
    return HAPPENED if any(job["began"] or job["state"] in store.LIVE for job in made) else DID_NOT


# postconditions.TABLE answers for programs; files and workers have records of their own.
CHECKS = {**dict.fromkeys(postconditions.TABLE, _program), **dict.fromkeys(postconditions.FILE_CHANGES, _file),
          "start_worker": _job}


def state_of(entry: dict) -> str:
    check = CHECKS.get(entry["tool"])
    if check is None:
        return UNKNOWN
    try:
        since = datetime.fromisoformat(next(h["at"] for h in entry["history"] if h.get("new") == "executed"))
        verdict = check(entry["tool"], entry["args"], since)
        running = entry.get("may_still_run")  # a timed-out tool's thread cannot be killed
        if verdict == DID_NOT and running and _process_identity(running["pid"]) == running:
            return UNKNOWN
        return verdict
    except Exception:  # noqa: BLE001 - what could not be read stays unknown
        return UNKNOWN


def settle(store) -> list:
    """Read every interrupted action of this store; what has an answer is recorded. Returns those lines."""
    said = []
    for entry in store.list_interrupted():
        tool, found = entry["tool"], state_of(entry)
        if found == UNKNOWN:
            store.looked(entry["id"], LINES["look"].get(tool, LINES["default"]))
            continue
        recorded = store.resolve(
            entry["id"], found == HAPPENED, actor="check", found=found,
            verification=postconditions.CONFIRMED if found == HAPPENED else None)
        if recorded:
            interpret_outcome(recorded, character_id=store.character_id)
            said.append(LINES[found].format(id=entry["id"], tool=tool))
    return said


def held(store, tool, args) -> str:
    """Why she may not file this one again by herself, or ""."""
    for entry in store.list_interrupted():
        if (entry["tool"], entry["args"]) == (tool, args):
            return LINES["waits"].format(id=entry["id"])
    missed = [row for row in store.peek() if (row["tool"], row["args"], row.get("found")) == (tool, args, DID_NOT)]
    return LINES["twice"] if len(missed) > 1 else ""
