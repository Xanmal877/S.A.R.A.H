"""Applications the screen is never captured beside (#80). While one has a window
that is not minimized, or that cannot be checked, nothing is captured. Only
`sarah_ctl.py screen` edits the list; no model tool can."""
import json
import logging
import unicodedata

from modules.memory.json_file_store import state_root, write_json_atomic
from modules.system.windows import KWinUnavailable, excluded_window_open

logger = logging.getLogger("ScreenExclusions")

DEFAULT_EXCLUDED = ("keepassxc", "bitwarden", "1password", "kwallet", "seahorse", "signal",
                    "telegram", "element", "neochat", "pinentry", "polkit", "ksshaskpass")


def _path():
    return state_root() / "screen_exclusions.json"


def _normalise(app):
    if not isinstance(app, str):
        raise ValueError("an application name is text")
    term = app.strip().casefold()
    if not term or any(unicodedata.category(c).startswith("C") for c in term):
        raise ValueError("an application name is not empty and has no control characters")
    return term


def operator_lists():
    """(added, allowed) as the operator left them. Raises OSError or ValueError."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], []
    except RecursionError:
        raise ValueError("the exclusion file is nested too deeply")
    if not isinstance(data, dict) or not all(isinstance(data.get(k), list) for k in ("excluded", "allowed")):
        raise ValueError("the exclusion file needs the lists 'excluded' and 'allowed'")
    return tuple([_normalise(app) for app in data[k]] for k in ("excluded", "allowed"))


def effective_terms():
    added, allowed = operator_lists()
    return [term for term in dict.fromkeys([*DEFAULT_EXCLUDED, *added]) if term not in allowed]


def _move(app, to_allowed):
    term = _normalise(app)
    lists = operator_lists()
    target, other = (lists[1], lists[0]) if to_allowed else (lists[0], lists[1])
    other[:] = [t for t in other if t != term]
    if term not in target:
        target.append(term)
    write_json_atomic(_path(), {"excluded": lists[0], "allowed": lists[1]})
    return term


def exclude(app):
    return _move(app, to_allowed=False)


def allow(app):
    return _move(app, to_allowed=True)


def blocked():
    """None when the screen may be captured, else why not. Never names the open application."""
    try:
        terms = effective_terms()
    except (OSError, ValueError):
        return "the exclusion list is unreadable"
    if not terms:
        return None
    try:
        found = excluded_window_open(terms)
    except KWinUnavailable as e:
        return f"open windows could not be checked ({e})"
    return "an excluded application is open" if found else None
