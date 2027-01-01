"""What the runtime itself sees wrong (#126): structured system answers, never model or page text."""

from datetime import datetime, timedelta
import os
import re
import shutil
import subprocess

from modules import auto_backup, usage
from modules.memory import local_mark
from modules.memory.json_file_store import state_root
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import project_events
from modules.soul.experience import lessons
from modules.soul.experience.postconditions import CONTRADICTED, TABLE
from modules.workers import store as workers

DISK_FLOOR = 5 * 2 ** 30
DISK_SHARE = 0.1
UNIT_TIMEOUT_S = 5
CONTRADICTION_AGE = timedelta(hours=48)
# A package name the check did not find is only the model's word, and no read-only tool answers for one.
NAMED_BY_THE_SYSTEM = ("service", "name")
_UNIT = re.compile(r"[\w@.:\\-]{1,120}\.service")


def failed_services():
    try:
        done = subprocess.run(["systemctl", "--failed", "--plain", "--no-legend", "--no-pager"],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=UNIT_TIMEOUT_S, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    names = (line.split()[0] for line in done.stdout.splitlines() if line.split())
    return {name: {} for name in names if _UNIT.fullmatch(name)}


def low_disks():
    found, seen = {}, set()
    try:
        for label, path in (("the system disk", "/"), ("the disk with my state", state_root())):
            device = os.stat(path).st_dev
            usage = shutil.disk_usage(path)
            if device not in seen and usage.free < min(DISK_FLOOR, usage.total * DISK_SHARE):
                found[label] = {}
            seen.add(device)
    except OSError:
        return None
    return found


def failed_backup():
    return {"the automatic backup": {}} if auto_backup.settings().get("failed_since") else {}


def running(unit: str) -> bool:
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", "--", unit], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=UNIT_TIMEOUT_S).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def paused_routes():
    """Model routes that are out of use after a usage-limit answer; a success ends it."""
    return {route: {} for route in usage.read()["pauses"]}


def contradicted_actions(character_id: str, now: datetime = None):
    """Recent actions whose check showed no effect, unless a later run of the same one did better."""
    since = ((now or datetime.now()) - CONTRADICTION_AGE).astimezone()
    ran = get_action_proposal_store(character_id).list(status="executed", limit=10 ** 6)
    latest = {}
    for entry in sorted(ran, key=lambda e: str(e.get("outcome_recorded_at"))):
        row = TABLE.get(entry.get("tool"))
        if row is None or not entry.get("verification"):
            continue
        if row.argument not in NAMED_BY_THE_SYSTEM:
            continue
        subject = lessons.subject_of(entry["tool"], entry.get("args"))
        latest[f"{entry['tool']} {subject}"] = entry
    return {subject: {local_mark.FIELD: bool(entry.get(local_mark.FIELD))}
            for subject, entry in latest.items()
            if entry["verification"] == CONTRADICTED and _after(entry, since)}


def _after(entry: dict, since: datetime) -> bool:
    try:
        return datetime.fromisoformat(entry["outcome_recorded_at"]).astimezone() >= since
    except (KeyError, TypeError, ValueError):
        return False


def ended_jobs() -> dict:
    """Until she has told him; the names are his and the ids the runtime's."""
    return {f"{job['worker']} {job['id']} ({job['state']})": {} for job in workers.untold()}


def observe(character_id: str) -> dict:
    """{kind: {subject: extra goal fields}}; None for a kind that could not be looked at."""
    return {"service-failed": failed_services(), "disk-low": low_disks(),
            "backup-failed": failed_backup(),
            "action-contradicted": contradicted_actions(character_id),
            "model-paused": paused_routes(), **project_events.recent(character_id),
            "job-ended": ended_jobs()}
