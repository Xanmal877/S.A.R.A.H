"""Permissions, stores, disk, backups and leftovers under the state root."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

from modules import audit_log, auto_backup, backup, restore_drill
from modules.doctor.finding import note, ok, problem, warning
from modules.tools import tool_counts

PUBLIC_FILES = ("hive_cert.pem",)
BULK = ("browser_profile", "watch", "backups")
OLD_BACKUP_DAYS = 7
_HALF_FILE = re.compile(r"tmp[a-z0-9_]{8}|.*\.tmp|\.heartbeat-.*|\.ollama_api_key-.*")
_NOTHING_YET = "Nothing has been stored yet."
_NO_STORES = "There are no stored memories or goals to load yet."


def _walk(base):
    for directory, dirs, names in os.walk(base):
        for name in dirs + names:
            yield Path(directory, name)


def _label(base, path) -> str:
    """Bulk folders hold the owner's own file names, so only the folder is named."""
    parts = path.relative_to(base).parts
    return parts[0] if parts[0] in BULK else "/".join(parts)


def _faults(base, path, info):
    mode = stat.S_IMODE(info.st_mode)
    if info.st_uid != os.getuid():
        yield "owner"
    if stat.S_ISLNK(info.st_mode):
        if path.name != "lock" or "browser_profile" not in path.parts:
            yield "link"
        return
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        yield "link"
    elif stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        yield "link"
    if mode & 0o077 and not (path.parent == base and path.name in PUBLIC_FILES and not mode & 0o022):
        yield "open"


def _listed(names) -> str:
    unique = sorted(set(names))
    more = f" and {len(unique) - 3} more" if len(unique) > 3 else ""
    return ", ".join(unique[:3]) + more


def permissions(env):
    if not env.roots:
        return note(_NOTHING_YET)
    found = []
    for base in env.roots:
        bad = {"open": [], "owner": [], "link": []}
        for path in (base, *_walk(base)):
            label = "the folder itself" if path == base else _label(base, path)
            for kind in _faults(base, path, path.stat() if path == base else path.lstat()):
                bad[kind].append(label)
        where, quoted = env.shown(base), shlex.quote(str(base))
        if bad["open"]:
            found.append(problem(f"Others on this machine can open items in {where}: {_listed(bad['open'])}.",
                                 f"chmod -R go-rwx {quoted}"))
        if bad["owner"]:
            found.append(problem(f"Items in {where} belong to another user: {_listed(bad['owner'])}.",
                                 f'sudo chown -R "$USER" {quoted}'))
        if bad["link"]:
            found.append(warning(f"Links or special files in {where}: {_listed(bad['link'])}.",
                                 "look at each one and remove those you did not make"))
        if not any(bad.values()):
            found.append(ok(f"{where} and everything in it is private to you."))
    return found


def stores(env):
    """The restore drill's loaders, in a child that refuses every write (load_stores.py)."""
    if not (env.root / "state").is_dir():
        return note(_NO_STORES)
    child = subprocess.run(
        [sys.executable, "-B", "-m", "modules.doctor.load_stores"], cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "SARAH_STATE_DIR": str(env.root)}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=restore_drill.DRILL_TIMEOUT_S, check=True)
    results = json.loads(child.stdout.splitlines()[-1])
    broken = [problem(f"The {label} store of {character} does not load ({kind}).",
                      "sarah_ctl.py restore DIR --yes, with a backup that passes verify-backup --drill")
              for character, label, kind in results if kind]
    return broken or ok(f"All stored data loads ({len(results)} stores).")


def free_disk(env):
    probe = env.root
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free / 2 ** 30
    text = f"{free:.1f} GB of disk is free where the state is kept."
    if free < 1:
        return problem(text, "free some disk space")
    return warning(text, "free some disk space") if free < 5 else ok(text)


def last_backup(env):
    folder = env.root / "backups"
    by_hand = sorted(path.name for path in folder.iterdir() if backup.is_stamped(path.name)
                     and (path / backup.MANIFEST).is_file()) if folder.is_dir() else []
    stamps = sorted(by_hand + [path.name[:16] for path in auto_backup.good(folder)])
    failed = [problem("The last automatic backup failed.", "sarah_ctl.py backups")] \
        if auto_backup.failed(folder) or auto_backup.settings().get("failed_since") else []
    if not stamps:
        return failed or note("There is no backup yet.", "sarah_ctl.py backup")
    made = datetime.strptime(stamps[-1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - made).total_seconds() / 86400
    text = f"The last good backup is {max(0, int(days))} days old."
    return [*failed, warning(text, "sarah_ctl.py backup") if days > OLD_BACKUP_DAYS else ok(text)]


def audit_chain(env):
    if not audit_log.names(env.root):
        return note("Nothing has been recorded in the audit log yet.")
    found, _, count = audit_log.verify(env.root)
    if found:
        return problem(f"The audit log was changed or damaged: {found}.", "sarah_ctl.py audit --verify")
    return ok(f"The audit log is intact ({count} lines).")


def _leftover(base, path) -> str | None:
    if ".unreadable-" in path.name:
        return "unreadable"
    if path.name.startswith((".drill-", "state.restoring-")):
        return "half"
    if ".before-restore-" in path.name:
        return "aside"
    if path.relative_to(base).parts[0] not in BULK and _HALF_FILE.fullmatch(path.name):
        return "half" if time.time() - path.lstat().st_mtime > 3600 else None
    return None


KINDS = (
    ("unreadable", warning, "Damaged files were set aside", "look at them, restore from a backup, then delete them"),
    ("half", warning, "Half-written files or folders were left behind", "delete them while Sarah is stopped"),
    ("aside", note, "State moved aside by a restore is still here", "delete it once you no longer need it"),
)


def leftovers(env):
    seen = {kind: [] for kind, *_ in KINDS}
    for base in env.roots:
        for path in _walk(base):
            if kind := _leftover(base, path):
                seen[kind].append(_label(base, path))
    found = [make(f"{text}: {_listed(seen[kind])}.", fix) for kind, make, text, fix in KINDS if seen[kind]]
    return found or ok("No leftover or half-written files.")


def tool_count_file(env):
    try:
        tool_counts.load(env.root / tool_counts.FILE)
    except Exception as e:  # noqa: BLE001 - any unreadable file is the same finding
        return [warning(f"The tool counts cannot be read ({type(e).__name__}), so runs are not counted.",
                        f"delete {tool_counts.FILE} where the state is kept")]
    return []


CHECKS = (permissions, stores, free_disk, last_backup, audit_chain, leftovers, tool_count_file)
