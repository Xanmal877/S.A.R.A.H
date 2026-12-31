"""`sarah_ctl.py inbox`: the operator's surface. Drop, edit and reopen exist only here."""
import argparse
from datetime import date
import sys

from modules.inbox import store, view

FIELDS = ("text", "kind", "project", "priority", "due", "next_step")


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
                        by="operator", only_from=only_from)
    print(view.line(item, _today()))


def _edit(args):
    changes = _given(args)
    if not changes:
        raise store.InboxError("give at least one of --text --kind --project --priority --due --next")
    item = store.change(args.character, args.person, args.item_id, changes, by="operator")
    print(view.line(item, _today()))


def _show(args):
    item = store.get(args.character, args.person, args.item_id)
    for name in ("id", "state", "kind", "priority", "project", "due", "source", "created", "changed"):
        print(f"{name:10}: {store.one_line(item[name]) or '-'}")
    print(f"{'text':10}: {store.one_line(item['text'])}")
    print(f"{'next step':10}: {store.one_line(item['next_step']) or '-'}")
    print("history:")
    for row in item["history"]:
        changes = row.get("changes") if isinstance(row.get("changes"), dict) else {}
        what = "; ".join(f"{name}: {old!r} -> {new!r}" for name, (old, new) in changes.items())
        print(store.one_line(f"{row.get('at')}  {row.get('by')}  {what or 'added'}").join(("  ", "")))


ACTIONS = {
    None: _list,
    "add": _add,
    "edit": _edit,
    "show": _show,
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
                       ("show", "one item with its history")):
        parsers[name] = actions.add_parser(name, help=text)
        parsers[name].add_argument("--person", default=argparse.SUPPRESS)
        if name != "add":
            parsers[name].add_argument("item_id", type=int, metavar="ID")
    parsers["add"].add_argument("text")
    parsers["edit"].add_argument("--text")
    for name in ("add", "edit"):
        parsers[name].add_argument("--project", default=argparse.SUPPRESS)
        _field_options(parsers[name])
