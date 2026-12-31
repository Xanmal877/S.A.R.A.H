"""`sarah_ctl.py files`: the operator shares folders. No model is involved."""
import sys

from modules.files import shared

CLOUD_WARNING = ("Text from this folder will now be sent to the cloud model in use, "
                 "whenever it searches or reads here.")


def _share(args) -> int:
    try:
        folder = shared.share(args.path, args.cloud)
    except (OSError, ValueError) as e:
        print(f"Not shared: {e}.", file=sys.stderr)
        return 1
    print(f"Shared, read-only: {folder}")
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
    for folder, cloud in sorted(folders.items()):
        print(f"{'local and cloud' if cloud else 'local only':15}  {folder}")
    return 0


def add_files_commands(sub):
    files = sub.add_parser("files", help="share folders Sarah may search and read (never change)")
    actions = files.add_subparsers(dest="files_action", required=True)
    p = actions.add_parser("share", help="let her search and read one folder")
    p.add_argument("path")
    p.add_argument("--cloud", action="store_true",
                   help="also with a cloud model: text from the folder is then sent to it")
    p.set_defaults(func=_share)
    p = actions.add_parser("unshare", help="stop sharing a folder")
    p.add_argument("path")
    p.set_defaults(func=_unshare)
    actions.add_parser("list", help="show the shared folders").set_defaults(func=_list)
    return actions
