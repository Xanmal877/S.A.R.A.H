"""Runs one job outside her process and says what became of it. Standard library only.

A job is a folder: job.json (what to run), runner.json and beat (who watches, and that it still does),
child.json (what runs), out (the last of its output), stop (end it), exit.json (the end), fenced (it was
once found lost, so it is never done).
State is read from those facts and from /proc, never from what was written last."""
import ctypes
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
OUT_OF_TIME = "it ran out of time"
INSIDE = "SARAH_WORKER"  # the state root of the job a process descends from
PR_SET_CHILD_SUBREAPER = 36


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
        end = ended.get("end", "lost")
        return "lost" if end == "done" and (folder / "fenced").exists() else end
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


def descendants(root: int) -> list:
    parents = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                with open(f"/proc/{entry}/stat", "rb") as stat:
                    parents[int(entry)] = int(stat.read().rsplit(b")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
    found = [root]
    for pid in found:
        found += [child for child, parent in parents.items() if parent == pid]
    return found[1:]


def _kill(pids) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _reap(child) -> None:
    """As subreaper it inherits what the job orphans; the job's own process stays Popen's."""
    child.poll()
    for pid in descendants(os.getpid()):
        if pid != child.pid and identity(pid).get("state") == "Z":
            try:
                os.waitpid(pid, os.WNOHANG)
            except OSError:
                pass


def _end_strays(child) -> dict:
    """What left the job's group (setsid) is still a descendant here: ended, and counted."""
    seen = set()
    until = time.monotonic() + 2.0
    while time.monotonic() < until:
        live = [pid for pid in descendants(os.getpid()) if identity(pid).get("state") not in (None, "Z")]
        if not live:
            break
        seen.update(live)
        _kill(live)
        time.sleep(0.05)
        _reap(child)
    return {"strays": len(seen), "left": [pid for pid in seen if identity(pid).get("state") not in (None, "Z")]}


def unit(folder: Path) -> str:
    return f"sarah-{folder.name}.scope"


def _own_scope(folder: Path) -> str:
    """The job's cgroup, when it was given one of its own; never one it shares."""
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as stream:
            path = next((line[3:].strip() for line in stream if line.startswith("0::")), "")
    except OSError:
        return ""
    return path if path.rsplit("/", 1)[-1] == unit(folder) else ""


def end_scope(folder: Path, cgroup) -> None:
    """For a job nobody watches: everything still in its own cgroup, whatever group it made itself."""
    if not cgroup or cgroup.rsplit("/", 1)[-1] != unit(folder):
        return
    try:
        pids = Path("/sys/fs/cgroup" + cgroup, "cgroup.procs").read_text(encoding="ascii").split()
    except OSError:
        return
    _kill(int(pid) for pid in pids if int(pid) != os.getpid())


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


def _waits(folder: Path) -> bool:
    if (folder / "exit.json").exists() or (folder / "child.json").exists():
        return False
    watcher = read(folder / "runner.json")
    return alive(watcher) if watcher else _age(folder / "job.json") < BIRTH_S


def _asked_earlier(folder: Path, job: dict) -> bool:
    mine = (job["created"], folder.name)
    return any(other != folder and (read(other / "job.json").get("created", mine[0]), other.name) < mine
               and _waits(other) for other in folder.parent.glob("job-*"))


def _slot(folder: Path, job: dict, signalled):
    """Wait for one of the `at_once` places; (the held lock, "") or (None, why not)."""
    while not (why := _told_to_end(folder, job, None, signalled)):
        _beat(folder)
        for number in range(0 if _asked_earlier(folder, job) else job["at_once"]):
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
                             env={**os.environ, INSIDE: os.path.dirname(job["stop_file"])},
                             stdin=subprocess.DEVNULL if task is None else subprocess.PIPE)
    write(folder / "child.json", {**identity(child.pid), "started": time.time(), "cgroup": _own_scope(folder)})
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
    end_group(saved, job["grace"], lambda: _reap(child))  # what it left behind ends with it
    child.wait()
    strays = _end_strays(child)
    output.join(5.0)
    end = "done" if child.returncode == 0 else "failed"
    if why:
        end = "failed" if why == OUT_OF_TIME else "stopped"
    return {"end": end, "why": why, "code": child.returncode, "late": bool(why) and child.returncode == 0,
            **strays, **output.keep(folder / "out")}


def run(folder: Path) -> None:
    signalled = []
    signal.signal(signal.SIGTERM, lambda *_: signalled.append(True))
    try:
        ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    except (OSError, AttributeError):
        pass  # without it a process that made its own session is not seen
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


if __name__ == "__main__":
    run(Path(sys.argv[1]))
