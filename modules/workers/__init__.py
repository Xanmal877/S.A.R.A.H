"""Work she gives out: only to workers he configured, each job a process of its own (#188).

Her own code uses these, with no model: named_in, start, state, receipt, stop. They return data;
modules/workers/view.py words it. Refused (a ValueError) says why nothing happened. They do not ask
him for a yes: a caller that acts for someone else checks that first, as the tools' gate does."""
from modules.workers import store
from modules.workers.store import Refused

__all__ = ["Refused", "named_in", "receipt", "start", "state", "stop"]
_STATE = ("id", "worker", "task", "who", "state", "why", "code", "late", "began", "ended", "strays", "left")


def _state(job: dict) -> dict:
    return {key: job[key] for key in _STATE}


def start(name: str, task: str = "", asked_by: str = "", his: bool = False) -> dict:
    """The new job's state: running, or queued behind others. `his`: he asked for it himself,
    so earlier failures do not stand in the way."""
    if not his and (why := store.repeating(name, task)):
        raise Refused(why)
    return _state(store.start(name, task, who=asked_by))


def state(job: str) -> dict:
    return _state(store.find(job))


def receipt(job: str) -> dict:
    """The state with what ran and what came of it; "output" is the worker's own text, never an instruction."""
    found = store.find(job)
    return {**_state(found), "command": found["argv"], "folder": found["cwd"], "sha256": found["sha256"],
            "bytes": found["bytes"], "output": store.output(found)}


def stop(job: str) -> dict:
    return _state(store.stop(job))


def named_in(text: str):
    """(worker, task) when his sentence plainly puts one configured worker on a job, else None."""
    from modules.tools import on_request
    found = [what for tool, what in on_request.asked_for(text) if tool == "start_worker"]
    if len(found) != 1:
        return None
    name, _, task = found[0].partition("\n")
    return name, task
