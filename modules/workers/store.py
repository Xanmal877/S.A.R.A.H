"""Starting, reading and stopping jobs. Kept under <state root>/workers: the newest 50 finished ones."""
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from modules import operator_stop
from modules.memory.json_file_store import private_dirs, state_root
from modules.workers import config, runner

KEEP = 50
QUEUE_MOST = 10
GRACE_S = 10.0
START_WAIT_S = 5.0
MEMORY_MAX = "4G"
LIVE = ("queued", "running")
LINES = json.loads(Path(__file__).with_name("lines.json").read_text(encoding="utf-8"))
_RUNNERS = []  # kept so a finished one is collected, not left a zombie


class Refused(ValueError):
    """Why nothing was started or found, in words for him."""


def root() -> Path:
    return Path(state_root()) / "workers"


def _job(folder: Path) -> dict:
    job = runner.read(folder / "job.json")
    if not job:
        return {}
    state = runner.state(folder)
    child, ended = runner.read(folder / "child.json"), runner.read(folder / "exit.json")
    if state == "lost":
        (folder / "fenced").touch(mode=0o600)  # whatever still arrives is evidence, never "done"
        if child and not runner.alive(runner.read(folder / "runner.json")):
            runner.end_group(child, job["grace"])  # nobody watches it, so nothing of it may go on
            runner.end_scope(folder, child.get("cgroup"))
    late = ended.get("late") or (state == "lost" and ended.get("end") == "done")
    return {**job, "state": state, "began": child.get("started"), "ended": ended.get("ended"),
            **{key: ended.get(key) for key in ("code", "why", "sha256", "bytes", "strays", "left")},
            "late": late, "folder": folder}


def jobs() -> list:
    """Newest first."""
    _RUNNERS[:] = [p for p in _RUNNERS if p.poll() is None]
    found = filter(None, map(_job, root().glob("job-*")))
    return sorted(found, key=lambda j: -j["created"])


def find(job_id: str) -> dict:
    found = next((j for j in jobs() if j["id"] == job_id), None)
    if not found:
        raise Refused(f"There is no job {str(job_id)[:20]!r}.")
    return found


def untold() -> list:
    """Ended jobs she has not told him of yet."""
    return [j for j in jobs() if j["state"] not in LIVE and not (j["folder"] / "told").exists()]


def told(ended: list) -> None:
    for job in ended:
        try:
            (job["folder"] / "told").touch(mode=0o600)
        except OSError:
            pass  # pruned meanwhile


def output(job: dict) -> str:
    try:
        return (job["folder"] / "out").read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _spec(worker: str, task: str) -> dict:
    spec = config.workers().get(worker)
    if spec is None:
        names = ", ".join(config.workers()) or "none is configured"
        raise Refused(f"There is no worker {str(worker)[:40]!r}. Workers: {names}.")
    if config.takes_task(spec) != bool(task.strip()):
        raise Refused(f"{worker} needs a task." if config.takes_task(spec) else f"{worker} takes no task.")
    if len(task) > config.TASK_CHARS or "\0" in task:
        raise Refused(f"A task is at most {config.TASK_CHARS} characters of text.")
    return spec


def repeating(worker: str, task: str) -> str:
    """Why she does not start it again by herself: the last two runs of it failed the same way."""
    ended = [j for j in jobs() if (j["worker"], j["task"]) == (worker, task) and j["state"] in ("done", "failed")]
    last = ended[:2]
    if len(last) < 2 or any((j["state"], j["code"], j["why"]) != ("failed", last[0]["code"], last[0]["why"])
                            for j in last):
        return ""
    how = last[0]["why"] or f"exit code {last[0]['code']}"
    said = LINES["repeating"].format(worker=worker, how=how, jobs=f"{last[1]['id']} and {last[0]['id']}")
    other = config.instead(worker)
    return said + (LINES["instead"].format(other=other) if other else "")


def _command(folder: Path) -> list:
    """In a scope of its own where systemd offers one: limited in memory, and a daemon restart leaves it."""
    command = [sys.executable, "-I", "-B", runner.__file__, str(folder)]
    session = os.environ.get("XDG_RUNTIME_DIR")
    if shutil.which("systemd-run") and session and os.path.exists(os.path.join(session, "bus")):
        return ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={runner.unit(folder)}",
                "-p", f"MemoryMax={MEMORY_MAX}", "--", *command]
    return command


def _new_folder() -> Path:
    private_dirs(root())
    while True:
        folder = root() / f"job-{secrets.token_hex(3)}"
        try:
            folder.mkdir(mode=0o700)
            return folder
        except FileExistsError:
            continue


def _record(folder: Path, worker: str, spec: dict, task: str, who: str) -> dict:
    return {"id": folder.name, "worker": worker, "task": task, "who": who, "created": time.time(),
            "argv": [task if a == config.TASK else a for a in spec["run"]],
            "stdin": task if spec.get("task") == "stdin" else None,
            "cwd": os.path.expanduser(spec["in"]), "minutes": spec["minutes"], "at_once": config.at_once(),
            "grace": GRACE_S, "stop_file": str(Path(state_root()) / "operator_stop.json")}


def _wait(done, seconds: float) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until and not done():
        time.sleep(0.05)


def _prune() -> None:
    for job in [j for j in jobs() if j["state"] not in LIVE][KEEP:]:
        shutil.rmtree(job["folder"], ignore_errors=True)


def _spawn(folder: Path):
    try:
        process = subprocess.Popen(_command(folder), start_new_session=True, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=folder)
    except OSError as e:
        shutil.rmtree(folder, ignore_errors=True)
        raise Refused(f"Nothing was started ({type(e).__name__}).") from None
    _RUNNERS.append(process)
    return process


def start(worker: str, task: str = "", who: str = "") -> dict:
    """Returns the job as it then stands: running, or queued behind others."""
    if refused := operator_stop.refusal():
        raise Refused(refused)
    spec = _spec(worker, task)
    if sum(j["state"] == "queued" for j in jobs()) >= QUEUE_MOST:
        raise Refused(f"{QUEUE_MOST} jobs already wait their turn.")
    folder = _new_folder()
    runner.write(folder / "job.json", _record(folder, worker, spec, task, who))
    free = sum(j["state"] in LIVE and j["id"] != folder.name for j in jobs()) < config.at_once()
    process = _spawn(folder)
    _wait(lambda: (folder / ("child.json" if free else "runner.json")).exists()
          or (folder / "exit.json").exists() or process.poll() is not None, START_WAIT_S)
    _prune()
    return find(folder.name)


def stop(job_id: str) -> dict:
    """Ends the job's whole group; a finished job stays as it ended."""
    job = find(job_id)
    if job["state"] in LIVE:
        (job["folder"] / "stop").touch(mode=0o600)
        _wait(lambda: runner.state(job["folder"]) not in LIVE, job["grace"] + 5)
    return find(job_id)
