"""Her four ways to a worker. Approval, limits and the stop switch are decided outside her."""
from modules.memory import provenance
from modules.soul.identity_state.identity_state import active_person_id
from modules import workers
from modules.workers import config, store, view


def cloud_may_read(job_id) -> bool:
    """Only the output of a worker he marked "cloud": true may reach a cloud model."""
    try:
        return config.cloud(store.find(job_id)["worker"])
    except (OSError, ValueError, KeyError):
        return False


def any_cloud_worker() -> bool:
    return any(spec.get("cloud") is True for spec in config.workers().values())


def _he_asked(worker: str, task: str) -> bool:
    return any(workers.named_in(str(text)) == (worker, task) for text in provenance.caller_words.get())


def start_worker(worker: str, task: str = ""):
    try:
        return view.line(workers.start(worker, task, asked_by=active_person_id.get() or "unattended",
                                       his=_he_asked(worker, task)))
    except workers.Refused as e:
        return f"Error: {e}"


def worker_status():
    return view.status()


def worker_report(job: str):
    try:
        return view.report(job)
    except workers.Refused as e:
        return f"Error: {e}"


def stop_worker(job: str):
    try:
        return view.line(workers.stop(job))
    except workers.Refused as e:
        return f"Error: {e}"
