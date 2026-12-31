"""Daily automatic backups (#104): checked, drilled, bounded.

A backup is built as `<time>-auto.partial` and takes its `<time>-auto` name only once
it has passed, or has a FAILED.txt inside, so a killed run never looks good."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import logging
import os
from pathlib import Path
import re
import shutil
import time

from modules import backup, operator_stop, quiet_hours, restore_drill
from modules.memory.json_file_store import _read_json, edit_json, private_dirs, state_root

logger = logging.getLogger("AutoBackup")

SETTINGS = "auto_backup.json"
FAILED_NOTE = "FAILED.txt"
START_DELAY_S = 600
CHECK_EVERY_S = 60
EVERY = timedelta(hours=24)
OLD = timedelta(days=3)
NEWEST, WEEKS = 7, 4
MIN_FREE = 2 * 2 ** 30
_AUTO = re.compile(r"(\d{8}T\d{6}Z)-auto")
_PARTIAL = re.compile(r"(\d{8}T\d{6}Z)-auto\.partial")


class _Stopped(Exception):
    pass


def utc_now() -> datetime:
    return datetime.fromtimestamp(time.time(), timezone.utc)


def folder():
    return state_root() / "backups"


def settings() -> dict:
    try:
        return _read_json(state_root() / SETTINGS, {})
    except (OSError, ValueError) as e:
        logger.warning("Could not read %s: %s", SETTINGS, type(e).__name__)
        return {}


def change(**values) -> None:
    with edit_json(state_root() / SETTINGS, {}) as data:
        data.update(values)


def is_auto(name: str) -> bool:
    return bool(_AUTO.fullmatch(name))


def made_at(path) -> datetime:
    return datetime.strptime(path.name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def _folders(base, pattern) -> list:
    if not base.is_dir() or base.is_symlink():
        return []
    return sorted(path for path in base.iterdir()
                  if pattern.fullmatch(path.name) and path.is_dir() and not path.is_symlink())


def _complete(base) -> list:
    return [path for path in _folders(base, _AUTO) if (path / backup.MANIFEST).is_file()]


def good(base) -> list:
    """Automatic backups that passed, oldest first."""
    return [path for path in _complete(base) if not (path / FAILED_NOTE).exists()]


def failed(base) -> list:
    return [path for path in _complete(base) if (path / FAILED_NOTE).exists()]


def size_of(path) -> int:
    return sum(entry.lstat().st_size for entry in path.rglob("*") if not entry.is_dir())


def due(now) -> bool:
    """No automatic backup, and no attempt, within a day of `now`."""
    times = [made_at(path) for path in _folders(folder(), _AUTO)]
    if attempted := settings().get("attempted_at"):
        times.append(datetime.fromisoformat(attempted))
    return all(abs(now - moment) > EVERY for moment in times)


def health_state(now=None) -> str:
    try:
        if settings().get("failed_since"):
            return "failed"
        kept = good(folder())
        return "old" if kept and (now or utc_now()) - made_at(kept[-1]) > OLD else "ok"
    except (OSError, ValueError):
        return "failed"


def _wanted(now) -> bool:
    return settings().get("enabled", True) and not operator_stop.is_stopped() and due(now)


@contextmanager
def _only_one(base):
    """True when no other process holds the backup folder."""
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def run_once(now=None) -> None:
    now = now or utc_now()
    if not _wanted(now):
        return
    private_dirs(folder())
    with _only_one(folder()) as mine:
        if mine and _wanted(now):
            _attempt(folder(), now)


def _attempt(base, now) -> None:
    _clean_partials(base)
    partial = base / f"{backup._stamp(now)}-auto.partial"
    try:
        try:
            problem = _make(base, partial, now)
        except _Stopped:
            raise
        except Exception as e:  # noqa: BLE001 - whatever breaks, the owner is told
            problem = str(e) or type(e).__name__
        _check_stop()
    except _Stopped:
        shutil.rmtree(partial, ignore_errors=True)
        return
    if problem:
        _record_failure(base, partial, now, problem)
    else:
        _record_good(base, partial, now)


def _check_stop() -> None:
    if operator_stop.is_stopped():
        raise _Stopped


def _make(base, partial, now) -> str | None:
    """Write, check and drill one backup; the reason it is no good, or None."""
    _check_space(base)
    backup.create_backup(partial)
    _check_stop()
    if problems := backup.verify_backup(partial):
        return "the backup does not match what was written: " + "; ".join(problems[:5])
    _check_stop()
    passed, report = restore_drill.run(partial, now=now)
    if passed:
        return None
    lines = report.splitlines()
    wrong = [line for line in lines if "FAILED" in line] or lines[-1:]
    return "a test restore could not load it: " + "; ".join(wrong[:5])


def _check_space(base) -> None:
    kept = good(base)
    need = max(MIN_FREE, 3 * size_of(kept[-1]) if kept else 0)
    free = shutil.disk_usage(base).free
    if free < need:
        raise OSError(f"not enough free space: {free / 2 ** 30:.1f} GB free, "
                      f"{need / 2 ** 30:.1f} GB needed")


def _record_failure(base, partial, now, problem) -> None:
    logger.warning("Automatic backup failed: %s", problem)
    if not failed(base) and (partial / backup.MANIFEST).is_file():
        try:
            with backup._create_private(partial / FAILED_NOTE) as note:
                note.write(f"This backup is not good: {problem}\n".encode())
            os.replace(partial, base / partial.name.removesuffix(".partial"))
        except OSError as e:
            logger.warning("Could not keep the failed backup: %s", type(e).__name__)
    shutil.rmtree(partial, ignore_errors=True)
    since = settings().get("failed_since") or now.isoformat(timespec="seconds")
    change(attempted_at=now.isoformat(), failed_since=since, reason=problem)


def _record_good(base, partial, now) -> None:
    made = base / partial.name.removesuffix(".partial")
    os.replace(partial, made)
    for path in failed(base):
        shutil.rmtree(path)
    _thin(base)
    change(attempted_at=now.isoformat(), failed_since=None, reason=None)
    logger.info("Automatic backup made: %s", made.name)
    change(copy_problem=_second_copy(made))


def _copy_target(path, same_disk):
    """The resolved folder for the second copy; ValueError says why it cannot be used."""
    if not path.is_dir():
        raise ValueError(f"{path} is not there (is the disk connected?)")
    path, root = path.resolve(), state_root()
    if path.is_relative_to(root):
        raise ValueError(f"{path} is inside the state folder")
    if not same_disk and path.stat().st_dev == root.stat().st_dev:
        raise ValueError(f"{path} is on the same disk as the state (--same-disk allows it)")
    return path


def _second_copy(made) -> str | None:
    """Copy a good backup to the second folder; what went wrong, or None."""
    wanted = settings().get("copy")
    if not wanted:
        return None
    try:
        dest = _copy_target(Path(wanted["path"]), wanted["same_disk"])
        _clean_partials(dest)
        _copy_checked(made, dest)
        _thin(dest)
    except (OSError, ValueError) as e:
        logger.warning("Second backup copy failed: %s", e)
        return str(e)
    return None


def _copy_checked(made, dest) -> None:
    partial = dest / f"{made.name}.partial"
    try:
        names = [entry["path"] for entry in backup._manifest(made)["files"]]
        backup._stage(made, partial, names)
        backup._copy(made / backup.MANIFEST, partial / backup.MANIFEST)
        if problems := backup.verify_backup(partial):
            raise ValueError("the copy does not match: " + "; ".join(problems[:5]))
        os.replace(partial, dest / made.name)
    finally:
        shutil.rmtree(partial, ignore_errors=True)


def set_copy(path, same_disk=False):
    """Set the second copy folder, or end it with None; returns the folder."""
    if path is None:
        change(copy=None, copy_problem=None)
        return None
    private_dirs(state_root())
    dest = _copy_target(Path(path).expanduser(), same_disk)
    change(copy={"path": str(dest), "same_disk": bool(same_disk)}, copy_problem=None)
    return dest


def _week(path):
    return made_at(path).isocalendar()[:2]


def _thin(base) -> None:
    """Keep the newest NEWEST good ones and the newest of each of WEEKS weeks before."""
    kept = good(base)
    taken = {_week(path) for path in kept[-NEWEST:]}
    weekly = {}
    for path in reversed(kept[:-NEWEST]):
        week = _week(path)
        if week not in taken and week not in weekly and len(weekly) < WEEKS:
            weekly[week] = path
    for path in kept[:-NEWEST]:
        if path not in weekly.values():
            shutil.rmtree(path)


def _clean_partials(base) -> None:
    """Remove what a killed run of ours left: the half backup and its drill copy."""
    for path in _folders(base, _PARTIAL):
        shutil.rmtree(base / f".drill-{path.name[:16]}", ignore_errors=True)
        shutil.rmtree(path)


class AutoBackup:
    """First try 10 minutes after start, then whenever a day has passed; off the event loop."""

    def __init__(self, clock_fn=lambda: time.clock_gettime(time.CLOCK_BOOTTIME)):
        self.clock_fn = clock_fn
        self._first = clock_fn() + START_DELAY_S
        self._check = -float("inf")
        self._task = None
        self._state = "ok"

    def poll(self, status: dict) -> None:
        now = self.clock_fn()
        if (now >= self._check and (self._task is None or self._task.done())
                and not quiet_hours.frees_computer()):
            self._check = now + CHECK_EVERY_S
            self._state = health_state()
            if now >= self._first:
                self._task = asyncio.create_task(self._run())
        status["backup_status"] = self._state

    async def _run(self) -> None:
        try:
            await asyncio.to_thread(run_once)
        except Exception as e:  # noqa: BLE001 - housekeeping must never break the loop
            logger.warning("Automatic backup failed: %s", type(e).__name__)
        self._state = health_state()
