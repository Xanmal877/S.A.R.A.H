"""`sarah_ctl.py service`."""
import sys

from modules.setup import env, install, plan, remove, update
from modules.setup.system import Failed, Host


def _install(host, args) -> int:
    return install.install(host, [name for name in env.FEATURES if getattr(args, name)], args.yes)


CHANGING = {
    "install": ("set up .venv and the user service, and start her", _install),
    "update": ("pull the branch by fast-forward and restart her",
               lambda host, args: update.update(host, args.yes)),
    "back": ("undo the last update", lambda host, args: update.back(host, args.yes)),
    "remove": ("stop and remove the service; her data stays",
               lambda host, args: remove.remove(host, args.yes)),
}


def command(args, host=None) -> int:
    host = host or Host()
    try:
        if args.service_action in CHANGING:
            return CHANGING[args.service_action][1](host, args)
        return plan.show(host)
    except Failed as e:
        print(e, file=sys.stderr)
    except KeyboardInterrupt:
        print("\nInterrupted. Run the same command again to finish.", file=sys.stderr)
    except OSError as e:
        print(f"Stopped: {e}", file=sys.stderr)
    return 1


def add_service_commands(sub) -> None:
    p = sub.add_parser("service", help="install, update, go back or remove the user service")
    p.set_defaults(func=command, service_action=None)
    actions = p.add_subparsers(dest="service_action")
    actions.add_parser("plan", help="what is there and what would change (default; changes nothing)")
    for name, (text, _) in CHANGING.items():
        action = actions.add_parser(name, help=text)
        action.add_argument("--yes", action="store_true", help="do not ask before going on")
        if name == "install":
            for feature in env.FEATURES:
                action.add_argument(f"--{feature}", action="store_true",
                                    help=f"also the {feature} packages")
