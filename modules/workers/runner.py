"""Runs one job outside her process and says what became of it. Standard library only.

A job is a folder: job.json (what to run), runner.json and beat (who watches, and that it still does),
child.json (what runs), out (the last of its output), stop (end it), exit.json (the end).
State is read from those facts and from /proc, never from what was written last."""
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

KEEP_BYTES = 20_000
STALE_S = 30.0
BIRTH_S = 15.0
TICK_S = 0.2
NICENESS = 10
FRESH_S = 60.0
OUT_OF_TIME = "it ran out of time"


def read(path) -> dict:
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def write(path: Path, data, raw=False) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as stream:
        stream.write(data if raw else json.dumps(data).encode())
    os.replace(temporary, path)


def identity(pid: int) -> dict:
    """The pid with its start time and boot, so a number used again is not the same process."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as stat:
            fields = stat.read().rsplit(b")", 1)[1].split()
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as boot:
            return {"pid": pid, "start": int(fields[19]), "boot": boot.read().strip(), "state": fields[0].decode()}
    except (OSError, ValueError, IndexError):
        return {}


def alive(saved: dict) -> bool:
    now = identity(saved.get("pid") or 0)
    return bool(now) and now["state"] != "Z" and all(now[k] == saved.get(k) for k in ("start", "boot"))


def _age(path: Path) -> float:
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return float("inf")


def state(folder: Path) -> str:
    """queued, running, done, failed, stopped or lost."""
    if ended := read(folder / "exit.json"):
        return ended.get("end", "lost")
    watcher = read(folder / "runner.json")
    if not watcher:
        return "queued" if _age(folder / "job.json") < BIRTH_S else "lost"
    if not alive(watcher) or _age(folder / "beat") > STALE_S:
        return "lost"
    return "running" if (folder / "child.json").exists() else "queued"


def _members(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except OSError:
        return False
    return True


def end_group(child: dict, grace: float, reap=lambda: None) -> None:
    """TERM, then KILL after `grace`; never a group whose number now belongs to another process."""
    group = child.get("pid")
    now = identity(group or 0)
    boot = identity(os.getpid()).get("boot")
    if not group or child.get("boot") != boot or (now and now["start"] != child.get("start")):
        return
    for sign, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 2.0)):
        if not _members(group):
            return
        try:
            os.killpg(group, sign)
        except OSError:
            return
        until = time.monotonic() + wait
        while time.monotonic() < until and _members(group):
            reap()
            time.sleep(0.05)


class _Output(threading.Thread):
    """Hashes everything and keeps the end of it."""
    def __init__(self, stream):
        super().__init__(daemon=True)
        self.stream, self.tail, self.size, self.hash = stream, b"", 0, hashlib.sha256()
        self.lock = threading.Lock()
        self.start()

    def run(self):
        while chunk := self.stream.read1(65536):
            with self.lock:
                self.hash.update(chunk)
                self.size += len(chunk)
                self.tail = (self.tail + chunk)[-KEEP_BYTES:]

    def keep(self, path: Path) -> dict:
        with self.lock:
            write(path, self.tail, raw=True)
            return {"sha256": self.hash.hexdigest(), "bytes": self.size}


def _beat(folder: Path) -> None:
    (folder / "beat").touch(mode=0o600)


def _told_to_end(folder: Path, job: dict, deadline, signalled) -> str:
    if signalled or (folder / "stop").exists():
        return "it was stopped"
    if os.path.lexists(job["stop_file"]):
        return "the operator stop"
    return OUT_OF_TIME if deadline and time.time() > deadline else ""


def _slot(folder: Path, job: dict, signalled):
    """Wait for one of the `at_once` places; (the held lock, "") or (None, why not)."""
    while not (why := _told_to_end(folder, job, None, signalled)):
        _beat(folder)
        for number in range(job["at_once"]):
            held = open(folder.parent / f"slot-{number}.lock", "w")
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                held.close()
                continue
            return held, ""
        time.sleep(TICK_S)
    return None, why


def _launch(folder: Path, job: dict):
    task = job.get("stdin")
    child = subprocess.Popen(job["argv"], cwd=job["cwd"], start_new_session=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL if task is None else subprocess.PIPE)
    write(folder / "child.json", {**identity(child.pid), "started": time.time()})
    if task is not None:
        try:
            child.stdin.write(task.encode())
            child.stdin.close()
        except OSError:
            pass  # it ended or closed its input without reading
    return child


def _watch(folder: Path, job: dict, child, signalled) -> dict:
    output = _Output(child.stdout)
    saved = read(folder / "child.json")
    deadline = saved["started"] + job["minutes"] * 60
    seen = 0
    while child.poll() is None and not _told_to_end(folder, job, deadline, signalled):
        _beat(folder)
        if output.size != seen:
            seen = output.size
            output.keep(folder / "out")
        time.sleep(TICK_S)
    why = _told_to_end(folder, job, deadline, signalled)
    end_group(saved, job["grace"], child.poll)  # what it left behind ends with it
    child.wait()
    output.join(5.0)
    end = "done" if child.returncode == 0 else "failed"
    if why:
        end = "failed" if why == OUT_OF_TIME else "stopped"
    return {"end": end, "why": why, "code": child.returncode, "late": bool(why) and child.returncode == 0,
            **output.keep(folder / "out")}


def run(folder: Path) -> None:
    signalled = []
    signal.signal(signal.SIGTERM, lambda *_: signalled.append(True))
    write(folder / "runner.json", identity(os.getpid()))
    _beat(folder)
    job = read(folder / "job.json")
    os.nice(NICENESS)
    held, why = _slot(folder, job, signalled)
    if held is None:
        ended = {"end": "stopped", "why": why, "code": None}
    else:
        try:
            ended = _watch(folder, job, _launch(folder, job), signalled)
        except OSError as e:
            ended = {"end": "failed", "why": f"it could not be started ({type(e).__name__})", "code": None}
    write(folder / "exit.json", {**ended, "ended": time.time()})


def started_lately(jobs: Path, worker: str) -> str:
    """The state of the newest job of this worker made within the last minute, or "none"."""
    found = [(read(folder / "job.json"), folder) for folder in jobs.glob("job-*")]
    lately = [(job["created"], folder) for job, folder in found
              if job.get("worker") == worker and time.time() - job.get("created", 0) < FRESH_S]
    return state(max(lately)[1]) if lately else "none"


if __name__ == "__main__":
    if sys.argv[1] == "--latest":  # --latest <jobs folder> -- <worker>
        print(started_lately(Path(sys.argv[2]), sys.argv[4]))
    else:
        run(Path(sys.argv[1]))
