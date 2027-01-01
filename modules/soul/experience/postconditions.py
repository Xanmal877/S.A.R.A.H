"""Did an approved action take effect? One read-only question per tool.

"confirmed" or "contradicted" only when the system answered; None otherwise,
which means neither. The answer's text is read for the verdict and dropped.
"""
import asyncio
import os
from typing import NamedTuple

from modules import operator_stop
from modules.system import containers
from modules.system.packages import pkg_manager
from modules.system.remote_shell import communicate_or_kill

CONFIRMED = "confirmed"
CONTRADICTED = "contradicted"
VERDICTS = (CONFIRMED, CONTRADICTED)
TRIES = 3
SETTLE_SECONDS = 1.0
CHECK_TIMEOUT_S = 5.0
_MAX_NAMES = 10
_LINES = {CONFIRMED: "effect confirmed", CONTRADICTED: "the check shows it did NOT take effect",
          None: "effect not checked"}


class Postcondition(NamedTuple):
    argument: str
    split: bool
    argv: object
    read: object
    expected: bool
    doubt: object = None


def _unit_argv(name):
    if set(name) & set("*?["):  # a pattern answers for several units, and the last one would count
        return None
    return ["systemctl", "show", "--property=LoadState,ActiveState,Type", "--no-pager", "--", name]


def _unit_active(name, code, out, err):
    unit = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    if code != 0 or unit.get("LoadState") != "loaded":
        return None
    if unit.get("ActiveState") == "active":
        return True
    return False if unit.get("ActiveState") in ("inactive", "failed") else None


def _unit_started(name, code, out, err):
    # A oneshot unit that did its work reads inactive, so that answers nothing.
    active = _unit_active(name, code, out, err)
    done_oneshot = "Type=oneshot" in out.splitlines() and "ActiveState=inactive" in out.splitlines()
    return None if done_oneshot else active


def _container_argv(name):
    binary = containers._binary()
    if not binary:
        return None
    return [binary, "inspect", "--type", "container", "--format",
            "{{.State.Running}} {{.State.Restarting}}", "--", name]


def _container_running(name, code, out, err):
    if code != 0:
        return None
    return {"true false": True, "false false": False}.get(out.strip())


def _package_argv(name):
    return [pkg_manager.mgr, "-Q", "--", name] if pkg_manager.mgr == "pacman" else None


def _package_installed(name, code, out, err):
    if name.startswith("-") or any(mark in name for mark in "/<>="):
        return None
    if code == 0:
        # Another package providing the name answers under its own name.
        return True if out.split()[:1] == [name] else None
    return False if code == 1 and f"package '{name}' was not found" in err else None


def _package_group(name):
    return [pkg_manager.mgr, "-Sg", "--", name]


_PACKAGE = ("package", True, _package_argv, _package_installed)
TABLE = {
    "start_service": Postcondition("service", True, _unit_argv, _unit_started, True),
    "restart_service": Postcondition("service", True, _unit_argv, _unit_started, True),
    "stop_service": Postcondition("service", True, _unit_argv, _unit_active, False),
    "start_container": Postcondition("name", False, _container_argv, _container_running, True),
    "restart_container": Postcondition("name", False, _container_argv, _container_running, True),
    "stop_container": Postcondition("name", False, _container_argv, _container_running, False),
    "install_package": Postcondition(*_PACKAGE, True, _package_group),
    "remove_package": Postcondition(*_PACKAGE, False, _package_group),
}


# File changes are read back from the disk instead of asked of a program (#187).
FILE_CHANGES = {"write_new_file": "wrote", "move_shared_file": "moved", "bin_shared_file": "binned",
                "undo_file_change": None}


def _on_disk(tool, args):
    from modules.files import changes, hands  # the file tools reach this module through the proposals

    kind = FILE_CHANGES[tool]
    row = (changes.find(args.get("number")) if kind is None
           else next((row for row in reversed(changes.rows()) if row["what"] == kind), None))
    if row is None:
        return None
    return CONFIRMED if hands.holds(row) and (kind is not None or row.get("undone")) else CONTRADICTED


async def _run(argv):
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env={**os.environ, "LC_ALL": "C"})
    out, err = await communicate_or_kill(proc, CHECK_TIMEOUT_S)
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


async def _state(row, name, run):
    argv = row.argv(name)
    if argv is None:
        return None
    state = row.read(name, *await run(argv))
    # A package group is never "installed" under its own name.
    if state is False and row.doubt and (await run(row.doubt(name)))[0] != 1:
        return None
    return state


async def _verdict(row, names, run):
    states = [await _state(row, name, run) for name in names]
    if any(state is (not row.expected) for state in states):
        return CONTRADICTED
    return CONFIRMED if all(state is row.expected for state in states) else None


def names_of(tool, args) -> list:
    """The targets a check of this call would ask about; empty when there is no check."""
    row = TABLE.get(tool)
    value = args.get(row.argument) if row and isinstance(args, dict) else None
    if not isinstance(value, str):
        return []
    names = value.split() if row.split else [value]
    return names if len(names) <= _MAX_NAMES else []


async def look(tool, args, seconds):
    """How each target is now (True, False, None: unanswered), asked once and within `seconds`."""
    names, states = names_of(tool, args), []
    try:
        async with asyncio.timeout(seconds):
            for name in names:
                states.append(await _state(TABLE[tool], name, _run))
    except Exception:  # noqa: BLE001 - what could not be read stays unknown
        pass
    return states + [None] * (len(names) - len(states))


async def check(tool, args, run=None, sleep=None):
    if tool in FILE_CHANGES:
        try:
            return _on_disk(tool, args)
        except Exception:  # noqa: BLE001 - an unanswered check is neither success nor failure
            return None
    row = TABLE.get(tool)
    if row is None:
        return None
    try:
        names = names_of(tool, args)
        if not names:
            return None
        verdict = None
        for attempt in range(TRIES):
            if attempt:
                await (sleep or asyncio.sleep)(SETTLE_SECONDS)
            if operator_stop.is_stopped():
                return None
            verdict = await _verdict(row, names, run or _run)
            if verdict == CONFIRMED:
                break
        return verdict
    except Exception:  # noqa: BLE001 - an unanswered check is neither success nor failure
        return None


def verdict_line(verdict):
    return _LINES.get(verdict, _LINES[None])


_HEARD = {CONFIRMED: " A check confirmed the effect.",
          CONTRADICTED: " A check showed the action did NOT take effect, although the tool reported no error."}


def heard(result, recorded):
    """The result as the model hears it: the verdict is not command output."""
    note = _HEARD.get((recorded or {}).get("verification"))
    return f"{result}{note}" if note else result


async def record_verified(store, proposal_id, tool, args, result, success, interpret):
    """Record a run's outcome with what the check found. A cancelled check still records it."""
    verdict = None
    try:
        if success:
            verdict = await check(tool, args)
    finally:
        recorded = store.record_outcome(proposal_id, result, success=success, verification=verdict)
        interpret(recorded)
    return recorded
