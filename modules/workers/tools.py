"""Her four ways to a worker. Approval, limits and the stop switch are decided outside her."""
from modules.soul.identity_state.identity_state import active_person_id
from modules.workers import config, store, view


def cloud_may_read(job_id) -> bool:
    """Only the output of a worker he marked "cloud": true may reach a cloud model."""
    try:
        return config.cloud(store.find(job_id)["worker"])
    except (OSError, ValueError, KeyError):
        return False


def any_cloud_worker() -> bool:
    return any(spec.get("cloud") is True for spec in config.workers().values())


def start_worker(worker: str, task: str = ""):
    try:
        job = store.start(worker, task, who=active_person_id.get() or "unattended")
    except store.Refused as e:
        return f"Error: {e}"
    return view.line(job)


def worker_status():
    return view.status()


def worker_report(job: str):
    try:
        return view.report(store.find(job))
    except store.Refused as e:
        return f"Error: {e}"


def stop_worker(job: str):
    try:
        return view.line(store.stop(job))
    except store.Refused as e:
        return f"Error: {e}"
