"""Take a checked snapshot into this state root. state/ is exchanged in one step, so an
interruption leaves the old state or the new one, never a mix."""
import ctypes
from datetime import datetime, timezone
import json
import os

from modules import audit_log, backup, upgrade
from modules.memory.json_file_store import daemon_lock, private_dirs, state_root, write_json_atomic
from modules.snapshot import Refused, actions, content, form
from modules.soul.goals.goals import NON_TERMINAL_STATUSES
from modules.soul.goals.own_goals import SELF

_AT_FDCWD, _RENAME_EXCHANGE = -100, 2


def install(path, growth, *, replace: bool = False) -> dict:
    """{"backup": path or None, "previous": where the old state went or None}."""
    with actions.opened(path, growth) as (manifest, scratch):
        stores = [form.stored(entry["path"]) for entry in manifest["files"]
                  if not entry["path"].endswith(content.PASSAGES)]  # inside episodes.sqlite
        for path_in in stores:
            if path_in.endswith("/goals.json"):
                _pause_own_goals(scratch / path_in)
        root = state_root()
        with daemon_lock():
            made = _prepare(root, replace)
            previous = _swap(root, scratch, stores)
    audit_log.note("state.imported", "snapshot", "replaced" if made else "into a clean state", "operator")
    return {"backup": made, "previous": previous}


def _pause_own_goals(path):
    """A goal of her own waits for the operator on the new computer."""
    data = json.loads(path.read_text(encoding="utf-8"))
    at = datetime.now().isoformat(timespec="microseconds")
    for goal in data["goals"].values():
        if goal.get("origin") == SELF and goal["status"] in NON_TERMINAL_STATUSES and not goal.get("paused"):
            goal.update(paused=True, paused_at=at)
            goal["history"].append({"at": at, "action": "set", "new": {"paused": True}, "source": "operator"})
    write_json_atomic(path, data)


def _own_data(state) -> bool:
    """Anything of hers; lock files and the upgrade record are not."""
    for folder, dirs, names in os.walk(state):
        if any(os.path.islink(os.path.join(folder, name)) for name in dirs):
            return True
        if any(not name.endswith(".lock") and name != "written_by.json" for name in names):
            return True
    return False


def _prepare(root, replace):
    """Refuse, or make the checked backup of what is about to be replaced."""
    if (root / "state").is_symlink():
        raise Refused("the state folder is a link")
    if not _own_data(root / "state"):
        return None
    if not replace:
        raise Refused("this installation already has data of her own; --replace takes a checked "
                      "backup first and then replaces it")
    try:
        upgrade.refuse_newer()
    except upgrade.Refused:
        raise Refused("the state here was written by a newer S.A.R.A.H; update this installation first") from None
    made = backup.create_backup(root / "backups" / f"{_stamp()}-before-import")
    if problems := backup.verify_backup(made):
        raise Refused(f"the backup before replacing is not good: {problems[0]}")
    return made


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _write_synced(path, data):
    private_dirs(path.parent)
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _sync_folder(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _stage(root, staging, scratch, paths):
    for path in paths:
        _write_synced(staging / path, (scratch / path).read_bytes())
    record = root / upgrade.WRITTEN_BY
    if record.is_file():
        _write_synced(staging / upgrade.WRITTEN_BY, record.read_bytes())
    for folder, _, _ in os.walk(staging):
        _sync_folder(folder)


def _exchange(new, old):
    """Swap two directories atomically (Linux renameat2)."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(_AT_FDCWD, os.fsencode(new), _AT_FDCWD, os.fsencode(old), _RENAME_EXCHANGE):
        error = ctypes.get_errno()
        raise OSError(error, f"this disk cannot swap the state in one step: {os.strerror(error)}")


def _swap(root, scratch, paths):
    """Build the new state beside the old one, then exchange them; returns where the old one is."""
    stamp = _stamp()
    staging = root / f".import-{stamp}"
    staging.mkdir(mode=0o700)
    live, new, aside = root / "state", staging / "state", root / f"state.before-import-{stamp}"
    swapped = False
    try:
        _stage(root, staging, scratch, paths)
        if os.path.lexists(live):
            _exchange(new, live)
            swapped = True
            os.rename(new, aside)
        else:
            os.rename(new, live)
        _sync_folder(root)
    finally:
        # After an exchange the staging folder holds the old state: never delete that.
        if not swapped:
            _remove(staging)
        elif not os.path.lexists(new):
            staging.rmdir()
    return aside if swapped else None


def _remove(staging):
    for folder, dirs, names in os.walk(staging, topdown=False):
        for name in names:
            os.unlink(os.path.join(folder, name))
        for name in dirs:
            os.rmdir(os.path.join(folder, name))
    os.rmdir(staging)
