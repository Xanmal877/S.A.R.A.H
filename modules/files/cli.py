"""`sarah_ctl.py files`: the operator shares folders. No model is involved."""
import sys

from modules.files import changes, hands, search, shared
from modules.files.tools import undo_file_change

CLOUD_WARNING = ("Text from this folder will now be sent to the cloud model in use, "
                 "whenever it searches or reads here.")


def _share(args) -> int:
    try:
        folder = shared.share(args.path, args.cloud, args.write)
    except (OSError, ValueError) as e:
        print(f"Not shared: {e}.", file=sys.stderr)
        return 1
    writes = folder in shared.writable()
    print(f"Shared, she may also write: {folder}" if writes else f"Shared, read-only: {folder}")
    print(CLOUD_WARNING if args.cloud else "Only a model running on this machine can use it.")
    return 0


def _unshare(args) -> int:
    try:
        removed = shared.unshare(args.path)
    except (OSError, ValueError) as e:
        print(f"Still shared: could not save the list ({e}).", file=sys.stderr)
        return 1
    print("No longer shared." if removed else "That folder was not shared.")
    return 0 if removed else 1


def _list(args) -> int:
    folders = shared.load()
    if not folders:
        print("No folder is shared.")
    writes = shared.writable()
    for folder, cloud in sorted(folders.items()):
        may = "  (she may write)" if folder in writes else ""
        print(f"{'local and cloud' if cloud else 'local only':15}  {folder}{may}")
    return 0


def _answer(text: str) -> int:
    failed = text.startswith(("Error", "Not read"))
    print(text, file=sys.stderr if failed else sys.stdout)
    return 1 if failed else 0


def _find(args) -> int:
    return _answer(search.find(args.name))


def _search(args) -> int:
    return _answer(search.search(args.text))


def _read(args) -> int:
    return _answer(search.read(args.path, args.start, args.lines))


def _changes(args) -> int:
    rows = changes.rows()
    if not rows:
        print("She has changed no files.")
    for row in rows:
        print(hands.line(row))
    return 0


def _undo(args) -> int:
    return _answer(undo_file_change(args.number))


def _add_changes(actions):
    actions.add_parser("changes", help="what she wrote, moved or binned").set_defaults(func=_changes)
    p = actions.add_parser("undo", help="take one of those changes back")
    p.add_argument("number", type=int)
    p.set_defaults(func=_undo)


def _add_lookups(actions):
    """The same lookups for the operator, without any model."""
    p = actions.add_parser("find", help="find files by name in the shared folders")
    p.add_argument("name")
    p.set_defaults(func=_find)
    p = actions.add_parser("search", help="find lines holding some text")
    p.add_argument("text")
    p.set_defaults(func=_search)
    p = actions.add_parser("read", help="print lines of one shared file")
    p.add_argument("path")
    p.add_argument("--start", type=int, default=1, metavar="LINE")
    p.add_argument("--lines", type=int, default=search.MAX_LINES, metavar="N")
    p.set_defaults(func=_read)


def add_files_commands(sub):
    files = sub.add_parser("files", help="shared folders she may search and read, and write in when you say so")
    actions = files.add_subparsers(dest="files_action", required=True)
    p = actions.add_parser("share", help="let her search and read one folder")
    p.add_argument("path")
    p.add_argument("--cloud", action="store_true",
                   help="also with a cloud model: text from the folder is then sent to it")
    may = p.add_mutually_exclusive_group()
    may.add_argument("--write", action="store_const", const=True, dest="write",
                     help="she may also make new files there, and move or bin files with your approval")
    may.add_argument("--read-only", action="store_const", const=False, dest="write", help="stop her writing there")
    p.set_defaults(func=_share)
    p = actions.add_parser("unshare", help="stop sharing a folder")
    p.add_argument("path")
    p.set_defaults(func=_unshare)
    actions.add_parser("list", help="show the shared folders").set_defaults(func=_list)
    _add_lookups(actions)
    _add_changes(actions)
