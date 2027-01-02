"""Private backup, verify and restore of the state root. Secrets and bulky data never go in."""
from contextlib import closing, contextmanager, nullcontext, suppress
from datetime import datetime, timezone
import ctypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3

from modules import audit_log
from modules.memory import forget_record, forget_replay
from modules.memory.json_file_store import locked_json, open_private_sqlite, private_dirs, state_root

MANIFEST = "MANIFEST.json"
TOP_FILES = ("operator_stop.json", "hive_config.json", "usage.json", "usage_limits.json",
             "quiet_hours.json", "remember.json", "tool_counts.json", "place.json", "kept_models.json")
EXCLUDED = ("ollama_api_key", "hive_secret", "hive_key.pem", "hive_cert.pem", "browser_profile",
            "heartbeat.json", "daemon.pid", "watch")
_UNFINISHED = ".unfinished"  # a staging folder that may still hold forgotten words
_AT_FDCWD, _RENAME_EXCHANGE = -100, 2
_SQLITE = (".sqlite", ".sqlite3", ".db")
_TRANSIENT = re.compile(r"(.*(\.lock|\.tmp|-wal|-shm|-journal)|tmp[a-z0-9_]{8}|\.heartbeat-.*)")


def create_backup(dest=None) -> Path:
    root = state_root()
    created = datetime.now(timezone.utc)
    dest = Path(dest).expanduser().resolve() if dest else root / "backups" / _stamp(created)
    made = _claim_destination(dest, root)
    try:
        _write_backup(root, dest, created)
    except BaseException:
        _discard(dest, made)
        raise
    return dest


def _write_backup(root, dest, created):
    sources, links = _sources(root)
    files = [_back_up(root, dest, relative) for relative in sources]
    if audit_log.names(root):
        with audit_log.locked(root):
            files += [_back_up(root, dest, name) for name in audit_log.names(root)]
    excluded = [name for name in EXCLUDED if os.path.lexists(root / name)]
    manifest = {"version": 1, "created_at": created.isoformat(timespec="seconds"),
                "root": str(root), "files": files, "excluded": excluded + links}
    with _create_private(dest / MANIFEST) as stream:
        stream.write(json.dumps(manifest, indent=2).encode())


def _discard(dest, made):
    """Remove a failed backup: the directory it made, or what it put into an empty one."""
    if made:
        shutil.rmtree(dest, ignore_errors=True)
        return
    for child in dest.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


@contextmanager
def scratch_restore(path, *, now=None):
    """A private throwaway state root holding a verified backup's files, removed on exit."""
    backup = Path(path).expanduser().resolve()
    names = [entry["path"] for entry in _manifest(backup)["files"]]
    root = state_root()
    folder = root / "backups"
    missing = [p for p in (folder, root) if not p.exists()]
    scratch = folder.resolve() / f".drill-{_stamp(now or datetime.now(timezone.utc))}"
    try:
        _claim_destination(scratch, root)
        try:
            _stage(backup, scratch, names)
            yield scratch
        finally:
            shutil.rmtree(scratch)
    finally:
        for made in missing:
            with suppress(OSError):
                made.rmdir()


def verify_backup(path) -> list[str]:
    backup = Path(path).expanduser().resolve()
    try:
        manifest = _manifest(backup)
        expected = {entry["path"]: entry for entry in manifest["files"]}
        problems = [problem for name, entry in expected.items()
                    if (problem := _check(backup, name, entry))]
    except (OSError, ValueError, KeyError, TypeError) as e:
        return [f"unreadable manifest: {e}"]
    found, links = _walk(backup)
    extra = set(found + links) - set(expected) - {MANIFEST}
    return problems + [f"extra file: {name}" for name in sorted(extra)]


def restore_backup(path, *, now=None, say=None) -> Path:
    backup = Path(path).expanduser().resolve()
    if problems := verify_backup(backup):
        raise ValueError("Backup failed verification: " + "; ".join(problems))
    root = state_root()
    stamp = _stamp(now or datetime.now(timezone.utc))
    names = [entry["path"] for entry in _manifest(backup)["files"]]
    top = [name for name in TOP_FILES if name in names]
    staging = root / f"state.restoring-{stamp}"
    logs = [name for name in names if audit_log.is_log(name)]
    if logs:  # the whole current log steps aside, so the restored chain is the only one
        top += sorted({*logs, *audit_log.names(root)})
    moves = {name: root / f"{name}.before-restore-{stamp}" for name in ["state", *top]}
    _remove_unfinished(root)
    if taken := [str(p) for p in [staging, *moves.values()] if os.path.lexists(p)]:
        raise FileExistsError(f"Already exists: {', '.join(taken)}")
    try:
        private_dirs(staging)
        (staging / _UNFINISHED).touch()
        _stage(backup, staging, names)
        applied = _forget_again(root, staging)
        (staging / _UNFINISHED).unlink()
        with audit_log.locked(root) if logs else nullcontext():
            _swap_in(root, staging, moves)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    audit_log.note("state.restored", "backup", "with its log" if logs else "log kept", "operator")
    if applied and say:
        say(f"Applied {applied} forgetting(s) made since that backup: what you told her to forget stays forgotten.")
    return moves["state"]


def _remove_unfinished(root):
    """What a killed restore left before its forgettings were applied."""
    for staging in root.glob("state.restoring-*"):
        if (staging / _UNFINISHED).is_file():
            shutil.rmtree(staging)


def _forget_again(root, staging) -> int:
    """The restored state keeps both records and forgets what either holds (#194)."""
    for live in (root / "state").glob(f"*/{forget_record.FILE}"):
        private_dirs(staging / "state" / live.parent.name)
        forget_record.merge(live, staging / "state" / live.parent.name / live.name)
    return forget_replay.apply(staging)


def _stage(backup, staging, names):
    private_dirs(staging / "state")
    for name in names:
        private_dirs((staging / name).parent)
        _copy(backup / name, staging / name)


def _swap_in(root, staging, moves):
    """Move the live files aside and the staged ones in; on any failure, undo
    every rename so the previous state is live again. state/ changes in one step."""
    private_dirs(root / "state")
    done, new = [], staging / "state"
    try:
        for name, aside in moves.items():
            if name == "state":
                exchange(new, root / name)
                done.append((None, new))
                os.rename(new, aside)
                done.append((new, aside))
                continue
            if os.path.lexists(root / name):
                os.rename(root / name, aside)
                done.append((root / name, aside))
            if os.path.lexists(staging / name):
                os.rename(staging / name, root / name)
                done.append((staging / name, root / name))
    except OSError:
        for back, now in reversed(done):
            if back is None:
                exchange(now, root / "state")
            else:
                os.rename(now, back)
        raise


def exchange(new, old):
    """Swap two directories atomically (Linux renameat2)."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(_AT_FDCWD, os.fsencode(new), _AT_FDCWD, os.fsencode(old), _RENAME_EXCHANGE):
        error = ctypes.get_errno()
        raise OSError(error, f"this disk cannot swap the state in one step: {os.strerror(error)}")


_STAMPED = re.compile(r"\d{8}T\d{6}Z")


def is_stamped(name: str) -> bool:
    return bool(_STAMPED.fullmatch(name))


def prune_backups(keep: int) -> list[Path]:
    """Delete all but the newest `keep` default backups (<root>/backups/<time>); returns what went."""
    if type(keep) is not int or keep < 1:
        raise ValueError("--keep must be 1 or more")
    folder = state_root() / "backups"
    if not folder.is_dir() or folder.is_symlink():
        return []
    ours = sorted(path for path in folder.iterdir()
                  if _STAMPED.fullmatch(path.name) and path.is_dir() and not path.is_symlink()
                  and (path / MANIFEST).is_file())
    doomed = ours[:-keep]
    for path in doomed:
        shutil.rmtree(path)
    return doomed


def _stamp(moment) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _claim_destination(dest, root) -> bool:
    """Take a new or empty private directory; True when this call made it."""
    if dest.is_relative_to(root / "state"):
        raise ValueError("A backup cannot be written inside the state it copies")
    private_dirs(dest.parent)
    try:
        dest.mkdir(mode=0o700)
    except FileExistsError:
        if any(dest.iterdir()):
            raise FileExistsError(f"Backup destination is not empty: {dest}") from None
        dest.chmod(0o700)
        return False
    return True


def _walk(base) -> tuple[list[str], list[str]]:
    """Relative paths of the (regular files, symlinks) below base."""
    files, links = [], []
    for directory, dirs, names in os.walk(base):
        for name in dirs + names:
            path = Path(directory, name)
            if path.is_symlink():
                links.append(path.relative_to(base).as_posix())
            elif name in names:
                files.append(path.relative_to(base).as_posix())
    return sorted(files), sorted(links)


def _sources(root) -> tuple[list[str], list[str]]:
    files, links = _walk(root / "state")
    wanted = [f"state/{name}" for name in files
              if not _TRANSIENT.fullmatch(PurePosixPath(name).name)]
    wanted += [name for name in TOP_FILES if (root / name).is_file()]
    return wanted, [f"state/{name}" for name in links]


def _back_up(root, dest, relative) -> dict:
    source, target = root / relative, dest / relative
    private_dirs(target.parent)
    if source.suffix in _SQLITE:
        _copy_sqlite(source, target)
    else:
        lock = source.with_name(source.name + ".lock")
        with locked_json(source) if lock.exists() else nullcontext():
            _copy(source, target)
    return {"path": relative, "bytes": target.stat().st_size, "sha256": _sha256(target)}


def _copy_sqlite(source, target):
    # mode=rw: never create the source, but allow recovery of a crashed writer's journal.
    with closing(sqlite3.connect(source.as_uri() + "?mode=rw", uri=True)) as live:
        with closing(open_private_sqlite(target)) as copy:
            live.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")


def _create_private(path):
    return open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))


def _copy(source, target):
    with open(source, "rb") as stream, _create_private(target) as out:
        while chunk := stream.read(1 << 20):
            out.write(chunk)


def _sha256(path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _manifest(backup) -> dict:
    manifest = json.loads((backup / MANIFEST).read_text(encoding="utf-8"))
    if manifest["version"] != 1:
        raise ValueError(f"unsupported version {manifest['version']!r}")
    return manifest


def _check(backup, name, entry) -> str | None:
    parts = PurePosixPath(name).parts
    if not (name in TOP_FILES or audit_log.is_log(name) or (len(parts) > 1 and parts[0] == "state" and ".." not in parts)):
        return f"unexpected path: {name}"
    path = backup / name
    if path.resolve() != path or not path.is_file():
        return f"missing file: {name}"
    if path.stat().st_size != entry["bytes"] or _sha256(path) != entry["sha256"]:
        return f"hash mismatch: {name}"
    if path.suffix in _SQLITE and (result := _integrity(path)) != "ok":
        return f"integrity check failed: {name}: {result}"
    return None


def _integrity(path) -> str:
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            return conn.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.Error as e:
        return str(e)
