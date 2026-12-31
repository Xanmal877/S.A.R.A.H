"""`sarah_ctl.py inbox`: the operator's surface. Drop, edit and reopen exist only here."""
import argparse
from datetime import date, datetime
import math
import re
import sys

from modules import edits
from modules.inbox import schedule, store, view
from modules.memory import forget_left

FIELDS = ("text", "kind", "project", "priority", "due", "next_step", "at")


def _today() -> str:
    return date.today().isoformat()


def _list(args):
    rows = view.ordered(store.items(args.character, args.person), _today(), args.project, args.all)
    for item in rows:
        print(view.line(item, _today()))
    if not rows:
        print("Nothing in the inbox." if args.all else "No open items.")


def _given(args) -> dict:
    return {name: getattr(args, name) for name in FIELDS if getattr(args, name, None) is not None}


def _add(args):
    given = _given(args)
    item, added = store.add(args.character, args.person, given.pop("text"), source="operator", **given)
    print(("Added " if added else "Already open, nothing added (change it with: inbox edit): ")
          + view.line(item, _today()))


def _move(args, state, only_from):
    item = store.change(args.character, args.person, args.item_id, {"state": state},
                        by="operator", only_from=only_from, revision=_noted(args))
    print(view.line(item, _today()))


def _noted(args) -> int:
    """The revision seen when the command started, or the one it was given."""
    if args.if_revision is not None:
        return args.if_revision
    return store.get(args.character, args.person, args.item_id).get("revision", 0)


def _replaced(item, noted) -> str:
    """What the last change replaced, with who set it and when."""
    if item.get("revision", 0) == noted:
        return ""
    *earlier, last = item["history"]
    said = ""
    for name, (old, _) in last["changes"].items():
        set_in = next((row for row in reversed(earlier) if name in row.get("changes", {})), item)
        by = set_in.get("by") or item["source"]
        who = "set by you" if by == "operator" else f"set by {by}"
        said += edits.replaced(store.one_line(old), who, set_in.get("at") or item["created"])
    return said


def _edit(args):
    changes = _given(args)
    if not changes:
        raise store.InboxError("give at least one of --text --kind --project --priority --due --at --next")
    noted = _noted(args)
    item = store.change(args.character, args.person, args.item_id, changes, by="operator", revision=noted)
    print(view.line(item, _today()))
    if said := _replaced(item, noted):
        print(said.strip())


def _erase(args):
    print(forget_left.erase_item(args.character, args.person, args.item_id))


def _show(args):
    item = store.get(args.character, args.person, args.item_id)
    for name in ("id", "state", "kind", "priority", "project", "due", "at", "source", "created", "changed"):
        print(f"{name:10}: {store.one_line(item.get(name, '')) or '-'}")
    print(f"{'revision':10}: {item.get('revision', 0)}")
    print(f"{'text':10}: {store.one_line(item['text'])}")
    print(f"{'next step':10}: {store.one_line(item['next_step']) or '-'}")
    print("history:")
    for row in item["history"]:
        changes = row.get("changes") if isinstance(row.get("changes"), dict) else {}
        what = "; ".join(f"{name}: {old!r} -> {new!r}" for name, (old, new) in changes.items())
        print(store.one_line(f"{row.get('at')}  {row.get('by')}  {what or 'added'}").join(("  ", "")))


def _snoozed(how: str, now: datetime) -> dict:
    if how == "tomorrow":
        return {"due": "tomorrow"}
    asked = re.fullmatch(r"([1-9]\d{0,3})([mh])", how)
    if not asked:
        raise store.InboxError("snooze by minutes or hours (30m, 2h) or until tomorrow")
    later = now.timestamp() + int(asked[1]) * {"m": 60, "h": 3600}[asked[2]]
    target = datetime.fromtimestamp(math.ceil(later / 60) * 60)
    # A time in the repeated autumn hour would be read as its first pass, already gone.
    while target.fold:
        target = datetime.fromtimestamp(target.timestamp() + 1800)
    return {"due": target.date().isoformat(), "at": f"{target:%H:%M}"}


def _snooze(args):
    noted = _noted(args)
    item = store.change(args.character, args.person, args.item_id, _snoozed(args.how, datetime.now()),
                        by="operator", only_from=("open",), revision=noted)
    print(view.line(item, _today()))
    if said := _replaced(item, noted):
        print(said.strip())


def _remind(args):
    schedule.set_reminders(args.character, args.switch == "on")
    print(f"Inbox reminders are {args.switch}.")


ACTIONS = {
    None: _list,
    "snooze": _snooze,
    "remind": _remind,
    "add": _add,
    "edit": _edit,
    "show": _show,
    "erase": _erase,
    "done": lambda args: _move(args, "done", ("open",)),
    "drop": lambda args: _move(args, "dropped", ("open",)),
    "reopen": lambda args: _move(args, "open", ("done", "dropped")),
}


def cmd_inbox(args) -> int:
    try:
        ACTIONS[args.inbox_command](args)
    except (OSError, ValueError) as e:
        print(f"Inbox: {e}", file=sys.stderr)
        return 1
    return 0


def _field_options(parser):
    parser.add_argument("--kind", help=", ".join(store.KINDS) + " (default task)")
    parser.add_argument("--priority", help=", ".join(store.PRIORITIES) + " (default normal)")
    parser.add_argument("--due", help="YYYY-MM-DD, today, tomorrow or a weekday; 'none' clears it")
    parser.add_argument("--next", dest="next_step", help="the next step")
    parser.add_argument("--at", help="HH:MM to remind at, on --due or today; 'none' clears it")


def add_inbox_commands(sub):
    top = sub.add_parser("inbox", help="your tasks, ideas and notes")
    top.add_argument("--project", help="only this project (with add or edit: set it)")
    top.add_argument("--all", action="store_true", help="include done and dropped items")
    top.add_argument("--person", default=store.OPERATOR, help=f"whose inbox (default {store.OPERATOR})")
    top.set_defaults(func=cmd_inbox)
    actions = top.add_subparsers(dest="inbox_command")
    parsers = {}
    for name, text in (("add", "add an item"), ("done", "mark an item done"), ("drop", "drop an item"),
                       ("edit", "change an item"), ("reopen", "open a done or dropped item"),
                       ("show", "one item with its history"),
                       ("erase", "erase an item's text and history (irreversible)")):
        parsers[name] = actions.add_parser(name, help=text)
        parsers[name].add_argument("--person", default=argparse.SUPPRESS)
        if name != "add":
            parsers[name].add_argument("item_id", type=int, metavar="ID")
        if name in ("done", "drop", "reopen", "edit"):
            _if_revision(parsers[name])
    parsers["add"].add_argument("text")
    parsers["edit"].add_argument("--text")
    for name in ("add", "edit"):
        parsers[name].add_argument("--project", default=argparse.SUPPRESS)
        _field_options(parsers[name])
    _reminder_commands(actions)


def _if_revision(parser):
    parser.add_argument("--if-revision", type=int, metavar="N", help="only if unchanged since revision N")


def _reminder_commands(actions):
    remind = actions.add_parser("remind", help="turn notifications for timed items on or off")
    remind.add_argument("switch", choices=("on", "off"))
    snooze = actions.add_parser("snooze", help="remind again later")
    snooze.add_argument("--person", default=argparse.SUPPRESS)
    snooze.add_argument("item_id", type=int, metavar="ID")
    snooze.add_argument("how", metavar="30m|2h|tomorrow")
    _if_revision(snooze)
