"""The unit file: written from sarah.service for this checkout, and recognised again."""
import difflib
import os
from pathlib import Path
import re

from modules.setup.system import Failed

NAME = "sarah.service"
TEMPLATE_CHECKOUT = "%h/Projects/repositories/S.A.R.A.H"
MARK = "Description=S.A.R.A.H. companion"
_UNUSABLE = re.compile(r'["\\$\x00-\x1f\x7f]')


def path(host) -> Path:
    return host.user_home / ".config/systemd/user" / NAME


def render(host) -> str:
    checkout = str(host.checkout)
    if _UNUSABLE.search(checkout):
        raise Failed(f"systemd cannot be given the path {checkout!r}. "
                     'Move the checkout to a path without ", $, backslashes or control characters.')
    escaped = checkout.replace("%", "%%")
    python = f"{TEMPLATE_CHECKOUT}/.venv/bin/python"
    lines = []
    for line in (host.checkout / NAME).read_text(encoding="utf-8").splitlines():
        if line.startswith("Exec"):
            line = line.replace(python, f'"{escaped}/.venv/bin/python"')
        lines.append(line.replace(TEMPLATE_CHECKOUT, escaped))
    return "\n".join(lines) + "\n"


def installed(host) -> str | None:
    target = path(host)
    if target.is_symlink():
        raise Failed(f"{target} is a link to another file, so it is left alone. "
                     "Remove the link yourself if Sarah should manage this unit.")
    try:
        return target.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


def is_sarah(text) -> bool:
    return MARK in text.splitlines()


def checkout_of(host, text) -> str | None:
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "WorkingDirectory":
            expanded = re.sub("%%|%h", lambda m: "%" if m[0] == "%%" else str(host.user_home),
                              value.strip())
            return os.path.realpath(expanded)
    return None


def is_ours(host, text) -> bool:
    return is_sarah(text) and checkout_of(host, text) == str(host.checkout)


def difference(old, new) -> list:
    return list(difflib.unified_diff(old.splitlines(), new.splitlines(), "installed", "new",
                                     lineterm="", n=1))


def write(host, text, stamp) -> Path | None:
    """Returns where the unit that was there before is now kept."""
    target, old = path(host), installed(host)
    if old == text:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    kept = None
    if old is not None:
        kept = target.with_name(f"{NAME}.before-{stamp}")
        number = 1
        while os.path.lexists(kept):
            number += 1
            kept = target.with_name(f"{NAME}.before-{stamp}-{number}")
        kept.write_bytes(target.read_bytes())
    partial = target.with_name(f".{NAME}.new")
    partial.write_text(text, encoding="utf-8")
    os.replace(partial, target)
    return kept
