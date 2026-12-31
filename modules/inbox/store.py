"""The inbox: each person's own tasks, ideas and notes, one inbox.json per character.

It is not her goals (modules/soul/goals) and nothing here acts on an item."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import re
import unicodedata

from modules.memory import local_mark
from modules.memory.json_file_store import locked_json, state_dir, write_json_atomic

logger = logging.getLogger("Inbox")

VERSION = 1
OPERATOR = "local:operator"
KINDS = ("task", "idea", "note")
PRIORITIES = ("high", "normal", "low")
STATES = ("open", "done", "dropped")
SOURCES = ("operator", "chat", "voice")
OPEN_LIMIT = 1000
HISTORY_LIMIT = 50
LIMITS = {"text": 1000, "project": 80, "next_step": 500}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class InboxError(ValueError):
    """A request the inbox refuses; nothing was changed."""


def one_line(value) -> str:
    kept = "".join(" " if unicodedata.category(c) in ("Cc", "Cs") else c for c in str(value))
    return " ".join(kept.split())


def parse_due(value, today: date) -> str:
    """'' (no date), YYYY-MM-DD, today, tomorrow, or the next such weekday (today counts)."""
    word = one_line(value).casefold()
    if word in ("", "none"):
        return ""
    if word in ("today", "tomorrow"):
        return (today + timedelta(days=word == "tomorrow")).isoformat()
    if word in WEEKDAYS:
        return (today + timedelta(days=(WEEKDAYS.index(word) - today.weekday()) % 7)).isoformat()
    if _is_date(word):
        return word
    raise InboxError(f"'{word[:40]}' is not a date: use YYYY-MM-DD, today, tomorrow or a weekday name")


def parse_at(value) -> str:
    """'' (no time) or a local HH:MM."""
    word = one_line(value).casefold()
    if word in ("", "none"):
        return ""
    if not _is_time(word.zfill(5)):
        raise InboxError(f"'{word[:40]}' is not a time: use HH:MM from 00:00 to 23:59")
    return word.zfill(5)


def _is_time(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value) is not None


def _is_date(value) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _clean(name, value, today) -> str:
    if name == "due":
        return parse_due(value, today)
    if name == "at":
        return parse_at(value)
    value = one_line(value)
    choices = {"kind": KINDS, "priority": PRIORITIES, "state": STATES}.get(name)
    if choices:
        if value.casefold() not in choices:
            raise InboxError(f"{name} must be one of: {', '.join(choices)}")
        return value.casefold()
    if len(value) > LIMITS[name]:
        raise InboxError(f"{name} is longer than {LIMITS[name]} characters")
    if name == "text" and not value:
        raise InboxError("text is empty")
    return value


_SHAPE = {
    "id": lambda v: type(v) is int and v > 0,
    "kind": KINDS.__contains__,
    "text": lambda v: isinstance(v, str) and bool(v),
    "project": lambda v: isinstance(v, str),
    "priority": PRIORITIES.__contains__,
    "due": lambda v: v == "" or (isinstance(v, str) and _is_date(v)),
    "next_step": lambda v: isinstance(v, str),
    "state": STATES.__contains__,
    "source": SOURCES.__contains__,
    "created": lambda v: isinstance(v, str),
    "changed": lambda v: isinstance(v, str),
    "history": lambda v: isinstance(v, list) and all(isinstance(row, dict) for row in v),
}


def _is_item(item) -> bool:
    return (isinstance(item, dict) and all(key in item and fits(item[key]) for key, fits in _SHAPE.items())
            and (item.get("at", "") == "" or _is_time(item["at"])))


def _tie_time(fields, item, today):
    """A time needs a date: a new time alone means today, and clearing the date clears it."""
    if fields.get("at") and not fields.get("due", item.get("due", "")):
        fields["due"] = today.isoformat()
    elif fields.get("due") == "" and item.get("at"):
        fields["at"] = ""


def _is_box(box) -> bool:
    if not (isinstance(box, dict) and type(box.get("count")) is int and isinstance(box.get("items"), list)
            and all(map(_is_item, box["items"]))):
        return False
    ids = [item["id"] for item in box["items"]]
    return len(set(ids)) == len(ids) and max(ids, default=0) <= box["count"]


def path_for(character) -> Path:
    return Path(state_dir(character)) / "inbox.json"


def _empty():
    return {"version": VERSION, "people": {}}


def read(character) -> dict:
    """The saved inbox, changing nothing. Raises ValueError if it cannot be trusted."""
    try:
        with open(path_for(character), encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return _empty()
    except RecursionError:
        raise ValueError("malformed inbox file") from None
    if isinstance(data, dict) and type(data.get("version")) is int and data["version"] != VERSION:
        raise InboxError(f"inbox.json is version {data['version']}, which this code does not know")
    if not (isinstance(data, dict) and data.get("version") == VERSION
            and isinstance(data.get("people"), dict) and all(map(_is_box, data["people"].values()))):
        raise ValueError("malformed inbox file")
    return data


def _read_or_set_aside(character) -> dict:
    """Call with the file locked. A damaged file is kept under another name."""
    try:
        return read(character)
    except InboxError:
        raise
    except ValueError as e:
        path = path_for(character)
        aside = path.with_name(f"{path.name}.unreadable-{datetime.now():%Y%m%dT%H%M%S%f}")
        os.rename(path, aside)
        logger.warning("The inbox file was unreadable (%s); kept it as %s and started empty",
                       type(e).__name__, aside)
        return _empty()


@contextmanager
def _editing(character, person):
    if not person:
        raise InboxError("no person: an inbox belongs to someone")
    with locked_json(path_for(character)) as path:
        data = _read_or_set_aside(character)
        box = data["people"].get(person, {"count": 0, "items": []})
        before = json.dumps(box)
        yield box
        if json.dumps(box) != before:
            data["people"][person] = box
            write_json_atomic(path, data)


def items(character, person) -> list:
    try:
        data = read(character)
    except InboxError:
        raise
    except ValueError:
        with locked_json(path_for(character)):
            data = _read_or_set_aside(character)
    return data["people"].get(person, {}).get("items", [])


def get(character, person, item_id) -> dict:
    return _find(items(character, person), item_id)


def count(character) -> int:
    return sum(len(box["items"]) for box in read(character)["people"].values())


def _find(rows, item_id) -> dict:
    for item in rows:
        if item["id"] == item_id:
            return item
    raise InboxError(f"no item #{item_id}")


def _check_room(rows):
    if sum(item["state"] == "open" for item in rows) >= OPEN_LIMIT:
        raise InboxError(f"the inbox is full ({OPEN_LIMIT} open items); finish or drop one first")


def add(character, person, text, *, source, kind="task", project="", priority="normal", due="",
        next_step="", at="", now=None) -> tuple[dict, bool]:
    """(item, True), or (the open item with the same words, False)."""
    now = now or datetime.now()
    given = {"kind": kind, "text": text, "project": project, "priority": priority, "due": due,
             "next_step": next_step, "at": at}
    fields = {name: _clean(name, value, now.date()) for name, value in given.items()}
    _tie_time(fields, {}, now.date())
    if not fields["at"]:
        del fields["at"]
    words = fields["text"].casefold()
    with _editing(character, person) as box:
        for item in box["items"]:
            if item["state"] == "open" and one_line(item["text"]).casefold() == words:
                return item, False
        _check_room(box["items"])
        box["count"] += 1
        stamp = now.isoformat(timespec="seconds")
        item = {"id": box["count"], **fields, "state": "open", "source": source, "created": stamp,
                "changed": stamp, "history": [{"at": stamp, "by": source, "changes": {}}]}
        box["items"].append(local_mark.mark(item))
    return item, True


def rewrite(character, person, item_id, change) -> None:
    """Operator forgot something: `change(item)` edits the record and its history in place."""
    with _editing(character, person) as box:
        change(_find(box["items"], item_id))


def _check_seen(item, fields, expect):
    """Refused when a field this edit sets was changed after revision `expect`; other fields do not matter."""
    now = item.get("revision", 0)
    if expect is None or expect == now:
        return
    since = [row for row in item["history"] if row.get("rev", 0) > expect]
    lost = expect > now or len(since) < now - expect
    seen = {}
    for row in since:
        for name, (old, _) in row.get("changes", {}).items():
            if name in fields and fields[name] != item.get(name, ""):
                seen.setdefault(name, old)
    if seen or lost:
        values = "; ".join(f"{name} was '{old}' when you saw it, is now '{item.get(name, '')}', yours is "
                           f"'{fields[name]}'" for name, old in seen.items())
        raise InboxError(f"item #{item['id']} changed since you saw it (revision {expect}, now {now})"
                         f"{': ' + values if values else ''}. Nothing was changed.")


def change(character, person, item_id, changes: dict, *, by, only_from=None, now=None, revision=None) -> dict:
    """Set the named fields and record what they were. `only_from`: states this is allowed in."""
    now = now or datetime.now()
    fields = {name: _clean(name, value, now.date()) for name, value in changes.items()}
    with _editing(character, person) as box:
        item = _find(box["items"], item_id)
        _check_seen(item, fields, revision)
        if only_from and item["state"] not in only_from:
            raise InboxError(f"item #{item_id} is {item['state']}")
        _tie_time(fields, item, now.date())
        differs = {name: [item.get(name, ""), value] for name, value in fields.items()
                   if item.get(name, "") != value}
        if not differs:
            return item
        if fields.get("state") == "open" and item["state"] != "open":
            _check_room(box["items"])
        stamp = now.isoformat(timespec="seconds")
        number = item.get("revision", 0) + 1
        item.update({name: new for name, (_, new) in differs.items()}, changed=stamp, revision=number)
        row = {"at": stamp, "by": by, "changes": differs, "rev": number}
        item["history"] = [*item["history"], row][-HISTORY_LIMIT:]
        if differs.keys() & LIMITS.keys():
            if by == "operator":  # restated by the operator
                item.pop(local_mark.FIELD, None)
            elif local_mark.stamp():
                item[local_mark.FIELD] = True
    return item
