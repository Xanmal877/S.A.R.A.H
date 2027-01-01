"""Turns a tool's own result into one of the closed answers of a question (#159); never a model.

A reader gets (result, mark of the last answer, cause) and returns (answer, mark) or None, which is
"no answer". The mark is a short fingerprint of what was seen, to tell "the same" from "new"."""

import ast
import hashlib
import json
import re

from modules.memory.provenance import OWN_RECORDS

FILLING_PERCENT = 80
FULL_PERCENT = 92
_SERVICE = re.compile(r"[\w@.:\\-]+\.service")
_WITHHELD = "kept on this computer and not shown"  # local_mark.note: she did not see it


def _mark(things) -> list:
    return sorted({hashlib.sha256(str(t).encode()).hexdigest()[:12] for t in things})[:40]


def only_names(mark: list, names: list) -> bool:
    """Whether what was marked holds none but these names."""
    return bool(mark) and set(mark) <= set(_mark(names))


def _text(result) -> str:
    """The tool's own words, without the label the executor puts first; an error says nothing."""
    text = result if isinstance(result, str) else ""
    for label in OWN_RECORDS.values():
        text = text.removeprefix(label)
    return "" if text.startswith("Error") else text.strip()


def failed_services(result, before, cause):
    text = _text(result)
    names = _SERVICE.findall(text)
    if names:
        mark = _mark(names)
        return ("the same as before" if set(mark) <= set(before) else "new ones"), mark
    if re.search(r"\b0 loaded units|^none\b", text, re.IGNORECASE):
        return "none", []
    return None


def disks(result, before, cause):
    return system_info(result, before, cause, memory_too=False)


def system_info(result, before, cause, memory_too=True):
    """The fullest of memory and disks."""
    try:
        data = result if isinstance(result, dict) else ast.literal_eval(_text(result))
        rows = [*data["disks"].values(), *([data["memory"]] if memory_too else [])]
        worst = max(float(row["percent"]) for row in rows)
    except (ValueError, SyntaxError, TypeError, KeyError, AttributeError):
        return None
    said = "nearly full" if worst >= FULL_PERCENT else "filling" if worst >= FILLING_PERCENT else "fine"
    return said, _mark([said])


def recent_changes(result, before, cause):
    text = _text(result)
    try:
        rows, _ = json.JSONDecoder().raw_decode(text)
    except ValueError:
        return None
    if not isinstance(rows, list) or (not rows and _WITHHELD in text):
        return None
    if not rows:
        return "none", []
    mark = _mark(json.dumps(row, sort_keys=True) for row in rows)
    return ("nothing new" if set(mark) <= set(before) else "new ones"), mark


def _container_rows(result):
    lines = _text(result).splitlines()
    return lines[1:] if lines and lines[0].startswith("CONTAINER") else None


def containers(result, before, cause):
    rows = _container_rows(result)
    if rows is None:
        return None
    stopped = [line.split()[-1] for line in rows if not re.search(r"\bUp\b", line)]
    return ("some stopped" if stopped else "all running"), _mark(stopped)


def memory(result, before, cause):
    text = _text(result)
    if not text or _WITHHELD in text:
        return None
    if text.startswith("No memory found"):
        return "nothing found", []
    mark = _mark([text])
    return ("the same as before" if mark == before else "something else"), mark


def identity(result, before, cause):
    text = _text(result)
    if not text:
        return None
    mark = _mark([text])
    return ("the same as before" if mark == before else "changed"), mark


def media(result, before, cause):
    text = _text(result)
    if not text:
        return None
    if text.startswith("No media"):
        return "nothing", _mark(["nothing"])
    status = re.search(r"\((Playing|Paused|Stopped)\)$", text, re.MULTILINE)
    if not status:  # a list of player names does not say whether anything plays
        return None
    return ("playing" if "(Playing)" in text else "a player, not playing"), _mark([text])


def _unit_state(result):
    text = _text(result)
    found = re.search(r"Active:\s*(\w+)", text)
    said = found[1] if found else text
    for state, pattern in (("failed", "failed"), ("stopped", "inactive|dead"), ("running", "active|running")):
        if re.search(rf"\b({pattern})\b", said, re.IGNORECASE):
            return state
    return None


def service(result, before, cause):
    state = _unit_state(result)
    return (state, _mark([state])) if state else None


def acted_on(result, before, cause):
    """The service or container an action was meant for."""
    *action, subject = cause.get("subject", "").split() or [""]
    if action and action[0].endswith("_container"):
        rows = _container_rows(result)
        if rows is None:
            return None
        row = next((line for line in rows if line.split()[-1:] == [subject]), "")
        said = "running" if re.search(r"\bUp\b", row) else "not running"
    else:
        state = _unit_state(result)
        if state is None:
            return None
        said = "running" if state == "running" else "not running"
    return said, _mark([said])


def project(result, before, cause):
    lines = (line.split(":", 1) for line in _text(result).splitlines() if ":" in line)
    rows = {key.strip(): value.strip() for key, value in lines}
    if "files" not in rows or "in progress" not in rows:
        return None
    if rows["in progress"] != "nothing":
        said = "half done"
    else:
        ahead = re.match(r"[1-9]\d* ahead", rows.get("upstream", ""))
        said = "open work" if rows["files"] != "clean" or ahead else "nothing open"
    return said, _mark([said])


def before_a_deadline(result, before, cause):
    found = project(result, before, cause)
    if found and found[0] == "half done":
        return "open work", _mark(["open work"])
    return found


def read_up(result, before, cause):
    """The addresses that came back; the same ones again are nothing new."""
    urls = re.findall(r"^   (https?://\S+)$", _text(result), re.MULTILINE)
    if not urls:
        return None
    mark = _mark(urls)
    return ("nothing new" if set(mark) <= set(before) else "new ones"), mark


READERS = {"read-up": read_up, "failed-services": failed_services, "machine-health": system_info,
           "recent-changes": recent_changes, "containers": containers, "remember": memory,
           "who-i-am": identity, "what-plays": media, "quiet-check": system_info,
           "service-failed": service, "disk-low": disks, "backup-failed": system_info,
           "action-contradicted": acted_on, "project-problem": project,
           "deadline-near": before_a_deadline}


def read(template: dict, result, before: list, cause: dict):
    """(answer, mark) from the template's closed list, or None."""
    reader = READERS.get(template.get("id"))
    found = reader(result, before, cause) if reader else None
    return found if found and found[0] in template.get("answers", ()) else None
