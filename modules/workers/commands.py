"""`sarah_ctl.py workers`: his own way to a worker, with no approval to give himself."""
import os
import sys

from modules import workers
from modules.memory.json_file_store import state_root
from modules.workers import config, runner, view


def _list(args) -> str:
    rows = [f"{name}: {spec['what']} ({spec['minutes']} min{', takes a task' if config.takes_task(spec) else ''}"
            f"{', changes nothing' if spec.get('changes') is False else ''})"
            for name, spec in config.workers().items()]
    return "\n".join(rows) or 'No workers. Add "workers" to hive_config.json.'


def _start(args) -> str:
    if os.environ.get(runner.INSIDE) == str(state_root()):
        raise workers.Refused("a worker job does not start workers; only he does")
    return view.line(workers.start(args.worker, args.task, asked_by="sarah_ctl", his=True))


def _status(args) -> str:
    return view.status()


def _stop(args) -> str:
    return view.line(workers.stop(args.job))


def _report(args) -> str:
    return view.report(args.job)


_COMMANDS = {"list": _list, "start": _start, "status": _status, "stop": _stop, "report": _report}


def cmd_workers(args) -> int:
    try:
        print(_COMMANDS[args.worker_command](args))
    except (OSError, ValueError) as e:
        print(f"Workers: {e}", file=sys.stderr)
        return 1
    return 0


def add_worker_commands(sub) -> None:
    parser = sub.add_parser("workers", help="your workers and their jobs: list, start, status, stop, report")
    parser.set_defaults(func=cmd_workers)
    actions = parser.add_subparsers(dest="worker_command", required=True)
    actions.add_parser("list", help="the workers you configured")
    start = actions.add_parser("start", help="put a worker on a job")
    start.add_argument("worker")
    start.add_argument("task", nargs="?", default="")
    actions.add_parser("status", help="what runs and what ended")
    for name, text in (("stop", "end a job"), ("report", "state, receipt and last output of a job")):
        actions.add_parser(name, help=text).add_argument("job")
