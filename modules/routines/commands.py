"""`sarah_ctl.py routines`: the only way, with the panel's three buttons, that a routine changes."""
import json
import sys
import time

from modules.routines import store, tasks, triggers, view
from modules.tools.tool_registry import registry, validate_arguments


def _trigger(args) -> dict:
    if args.at:
        return triggers.daily(args.at, args.days)
    if args.every is not None:
        return triggers.every(args.every)
    return triggers.once(args.once) if args.once else triggers.event(args.on_event)


def _value(text):
    try:
        found = json.loads(text)
    except ValueError:
        return text
    return found if isinstance(found, (int, float)) and not isinstance(found, bool) else text


def _task(args) -> dict:
    if args.goal:
        return {"kind": "goal", "goal": args.goal}
    if not args.tool:
        return {"kind": "digest" if args.digest else "briefing"}
    given = json.loads(args.args)
    if not isinstance(given, dict):
        raise ValueError("--args is a JSON object")
    if args.tool in tasks.TOOLS:
        from modules.tools import init_tools  # noqa: F401 - registers the signatures
        try:
            validate_arguments(registry.get_tool(args.tool), given)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{args.tool} does not take those arguments: {e}") from None
    task = {"kind": "tool", "tool": args.tool, "args": given}
    if args.want:
        task.update(want=args.want, value=_value(args.value or ""), path=args.path)
    return task


def _add(args, say) -> None:
    row = store.add(args.character, args.name, _trigger(args), _task(args), time.time(), zone=args.zone,
                    deadline_min=args.deadline, max_runtime_s=args.max_runtime, retries=args.retries,
                    notify=args.notify)
    say(f"Added: {view.line(row, time.time())}")


def _list(args, say) -> None:
    rows = store.load(args.character)["routines"]
    for row in rows:
        say(view.line(row, time.time()))
    if not rows:
        say("No routines.")


def _show(args, say) -> None:
    row = store.find(store.load(args.character), args.name)
    say(view.line(row, time.time()))
    say(f"  {view.limits(row)}")
    for run in reversed(row["runs"]):
        say(f"  {view.run_line(run)}")
    if not row["runs"]:
        say("  not run yet")


def _switch(args, say) -> None:
    row = store.set_on(args.character, args.name, args.routine_command == "on", time.time())
    say(f"{row['name']} is {args.routine_command}.")


def _remove(args, say) -> None:
    say(f"Removed: {store.remove(args.character, args.name)['name']}")


def _run(args, say) -> None:
    row = store.request_run(args.character, args.name, time.time())
    say(f"{row['name']}: the daemon runs it within seconds, unless she is stopped or it is quiet time. "
        f"Result: sarah_ctl.py routines show {row['id']}")


_COMMANDS = {"add": _add, "list": _list, "show": _show, "on": _switch, "off": _switch,
             "remove": _remove, "run": _run}


def cmd_routines(args) -> int:
    try:
        _COMMANDS[args.routine_command](args, print)
    except (OSError, ValueError) as e:
        print(f"Routines: {e}", file=sys.stderr)
        return 1
    return 0


def _add_add_command(actions) -> None:
    p = actions.add_parser("add", help="a new routine: one trigger and one task")
    p.add_argument("name")
    trigger = p.add_mutually_exclusive_group(required=True)
    trigger.add_argument("--at", help="HH:MM, on the --days")
    trigger.add_argument("--every", type=int, metavar="MINUTES", help=f"{triggers.MIN_EVERY_MIN} or more")
    trigger.add_argument("--once", metavar="YYYY-MM-DDTHH:MM")
    trigger.add_argument("--on-event", choices=triggers.EVENTS)
    p.add_argument("--days", default="daily", help="with --at: mon-fri, sat,sun or daily")
    task = p.add_mutually_exclusive_group(required=True)
    task.add_argument("--tool", help=f"one of {', '.join(tasks.TOOLS)}")
    task.add_argument("--digest", action="store_true")
    task.add_argument("--briefing", action="store_true")
    task.add_argument("--goal", metavar="ID", help="one unattended round on your goal")
    p.add_argument("--args", default="{}", help="the tool's fixed arguments as JSON")
    p.add_argument("--want", choices=("equals", "contains", "lacks", "below", "above"),
                   help="speak only when the result does not hold this")
    p.add_argument("--value")
    p.add_argument("--path", default="", help="the part of a JSON result to compare")
    p.add_argument("--zone", help="IANA time zone (default: this computer's)")
    p.add_argument("--deadline", type=int, metavar="MINUTES", help="how late it may still run (default 60)")
    p.add_argument("--max-runtime", type=int, metavar="SECONDS", help="default 60, at most 600")
    p.add_argument("--retries", type=int, help="0 to 5 (default 2)")
    p.add_argument("--notify", action="store_true", help="also tell you by notification")


def add_routine_commands(sub) -> None:
    parser = sub.add_parser("routines", help="your routines: add, list, show, on, off, remove, run")
    parser.set_defaults(func=cmd_routines)
    actions = parser.add_subparsers(dest="routine_command", required=True)
    _add_add_command(actions)
    actions.add_parser("list", help="every routine and when it runs next")
    for name, text in (("show", "one routine and its last runs"), ("on", "resume it"),
                       ("off", "stop it; the others go on"), ("remove", "delete it"), ("run", "run it now")):
        actions.add_parser(name, help=text).add_argument("name", help="its number or name")
