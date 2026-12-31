"""`sarah_ctl.py projects`: the operator's overview. No model is involved."""
from datetime import datetime
import os
import sys

from modules.files import shared

from modules.inbox import store as inbox_store
from modules.inbox import view as inbox_view
from modules.projects import store, view
from modules.projects.overview import NO_MATCH, Overview

NAME_WIDTH = 24
BRANCH_WIDTH = 20


def _row(project) -> str:
    when = f"{project.committed:%Y-%m-%d}" if project.committed else "-"
    files = "-" if project.problem else view.dirty(project)
    notes = [*view.attention(project), view.since(project)]
    return (f"{project.name:{NAME_WIDTH}}  {project.branch or '-':{BRANCH_WIDTH}}  {when:10}  "
            f"{files:24}  {'; '.join(filter(None, notes))}").rstrip()


def _list(args) -> int:
    overview = Overview(True, args.character)
    if nothing := overview.nothing():
        print(nothing)
        return 0
    projects = overview.read()
    print(f"{'project':{NAME_WIDTH}}  {'branch':{BRANCH_WIDTH}}  {'committed':10}  {'files':24}  needs attention")
    for project in projects:
        print(_row(project))
    if overview.finder.cut:
        print(f"(cut: {overview.finder.cut}; there may be more)")
    print(view.NOT_FETCHED)
    store.move(args.character, projects)
    return 0


def _inbox_lines(args, project) -> list:
    """Every person's open items filed under this project's folder name."""
    today = datetime.now().date().isoformat()
    try:
        people = inbox_store.read(args.character)["people"]
    except (OSError, ValueError) as e:
        return [f"the inbox could not be read: {e}"]
    rows = [item for box in people.values() for item in box["items"]]
    return [inbox_view.line(item, today)
            for item in inbox_view.ordered(rows, today, project.path.name)]


def _show(args) -> int:
    overview = Overview(True, args.character)
    paths = overview.named(args.name)
    if len(paths) != 1:
        several = ", ".join(overview.names[path] for path in paths)
        print(f"Several projects have that name: {several}" if paths
              else overview.nothing() or NO_MATCH, file=sys.stderr)
        return 1
    project = overview.read(paths)[0]
    print(view.details(project))
    print(f"attention   : {'; '.join(view.attention(project)) or 'nothing'}")
    if items := _inbox_lines(args, project):
        print("inbox items:")
        print("\n".join(f"  {item}" for item in items))
    print(view.NOT_FETCHED)
    store.move(args.character, [project])
    return 0


def _result_file(project, named: str) -> str:
    """The file as a path inside the project; ValueError when it is not one."""
    target = shared.real_path(project / os.path.expanduser(named))
    if not target.is_relative_to(project) or not target.is_file():
        raise ValueError("that is not a file inside the project")
    return str(target.relative_to(project))


def _watch(args) -> int:
    overview = Overview(True, args.character)
    paths = overview.named(args.name)
    if len(paths) != 1:
        print(overview.nothing() or NO_MATCH, file=sys.stderr)
        return 1
    try:
        named = _result_file(paths[0], args.file) if args.file else ""
        store.set_watch(args.character, str(paths[0]), named)
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    print(f"Watching {named} in {args.name}." if named else f"No file is watched in {args.name}.")
    return 0


def add_project_commands(sub):
    projects = sub.add_parser("projects", help="the git projects in shared folders (read-only)")
    projects.set_defaults(func=_list)
    actions = projects.add_subparsers(dest="projects_action")
    show = actions.add_parser("show", help="one project in detail")
    show.add_argument("name")
    show.set_defaults(func=_show)
    watch = actions.add_parser("watch", help="name a project's last-run result file; no FILE stops it")
    watch.add_argument("name")
    watch.add_argument("file", nargs="?", default="")
    watch.set_defaults(func=_watch)
