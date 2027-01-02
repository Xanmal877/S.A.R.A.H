"""What still holds forgotten words, the command that removes each, and the two erasers.

His goals and inbox items are his own work: nothing here changes one unless he asked.
Nothing returns, prints or logs the words themselves.
"""
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3

from modules import audit_log
from modules.inbox import store as inbox_store
from modules.memory import forget_record
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.forget_quotes import FORGOTTEN, quoting, scrubbed, sentence_blank
from modules.memory.json_file_store import state_root
from modules.memory.semantic_memory import get_semantic_store
from modules.memory.sqlite_reader import read_rows
from modules.soul.goals import controls
from modules.soul.goals.goals import UNATTENDED, get_goal_store

PARAPHRASE = "A paraphrase is not found by any of this."
_ENDED = ("completed", "abandoned")
_CHUNK = 1 << 20
_ONLY_FORGOTTEN = re.compile(r"(?:\[forgotten\][\s.!?]*)+")
_ESCAPE = re.compile(r'''\\(u[0-9a-fA-F]{4}|["\\/bfnrt])''')
_STAMPED = re.compile(r"\d{8}T\d{6}Z")  # the names prune-backups removes


def _quoting(texts):
    """As `quoting`, and also as the inbox stores text: on one line."""
    return quoting([*texts, *(" ".join(t.split()) for t in texts if isinstance(t, str))])


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def his_work(character) -> tuple:
    """([(goal id, its texts)], [(item number, its texts)]) of his goals and inbox items."""
    goals = [(goal_id, list(_strings(goal))) for goal_id, goal in get_goal_store(character).to_dict()["goals"].items()
             if goal.get("origin") != "self" and goal.get("person_id") in UNATTENDED]
    box = inbox_store.read(character)["people"].get(inbox_store.OPERATOR, {})
    return goals, [(item["id"], list(_strings(item))) for item in box.get("items", [])]


def _of_his(character, quoted, work=None) -> tuple:
    return tuple([number for number, texts in rows if any(map(quoted, texts))]
                 for rows in work or his_work(character))


def _memories(character, quoted) -> list:
    """(kind, id, database) of his other facts and episodes that hold the words."""
    found = []
    for name, store, table, key, column in (
            ("fact", get_semantic_store(character), "facts", "fact_id", "value"),
            ("episode", get_episodic_store(character), "episodes", "id", "content")):
        rows = read_rows(store.storage_path,
                         f"SELECT {key}, person_id, {column} FROM {table} WHERE character_id = ?",
                         [character], strict=True)
        found += [(name, row[0], store.storage_path) for row in rows
                  if row[1] in UNATTENDED and quoted(row[2])]
    return found


def _records(character, quoted) -> tuple:
    """(lines for the records that hold the words, the files those lines account for)."""
    ctl = "sarah_ctl.py" if character == "sarah" else f"sarah_ctl.py -c {character}"
    goals, items = _of_his(character, quoted)
    lines = [f"goal {goal_id}: {ctl} goals erase {goal_id}" for goal_id in goals]
    lines += [f"inbox item #{number}: {ctl} inbox erase {number}" for number in items]
    listed = set()
    if goals:
        listed.add(Path(get_goal_store(character).storage_path))
    if items:
        listed.add(inbox_store.path_for(character))
    for name, number, path in _memories(character, quoted):
        lines.append(f"{name} #{number}: {ctl} forget-{name} {number} --reason forgotten")
        listed.add(Path(path))
    return lines, listed


def _plain(data: bytes) -> str:
    """The bytes as text, with JSON's escapes undone."""
    text = _ESCAPE.sub(lambda m: json.loads(f'"{m[0]}"'), data.decode("utf-8", "replace"))
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _file_holds(path, quoted) -> bool:
    """Read in pieces that overlap, so a large file is never loaded whole."""
    tail = b""
    try:
        with open(path, "rb") as stream:
            while chunk := stream.read(_CHUNK):
                # A database holds the words as they are, a JSON file escaped.
                if quoted((tail + chunk).decode("utf-8", "replace")) or quoted(_plain(tail + chunk)):
                    return True
                tail = chunk[-65536:]
    except OSError:
        return False
    return False


def _files(folder):
    for current, _, names in os.walk(folder):
        for name in names:
            path = Path(current, name)
            if path.is_file() and not path.is_symlink():
                yield path


def _where(path, root) -> str:
    """The one line for a file that holds the words."""
    parts = path.relative_to(root).parts
    if parts[0].startswith("state.before-import-"):
        return f"folder {parts[0]}: sarah_ctl.py snapshot kept --remove {parts[0]}"
    if parts[0] == "backups" and len(parts) > 2:
        command = ("sarah_ctl.py prune-backups --keep N (keeps the newest N)"
                   if _STAMPED.fullmatch(parts[1]) else f"rm -r -- {shlex.quote(str(root / 'backups' / parts[1]))}")
        return f"backup {parts[1]}: {command}"
    return f"file {path}: no command removes it"


def _elsewhere(quoted, listed) -> list:
    root = state_root()
    found = set()
    for path in _files(root):
        line = None if path in listed else _where(path, root)
        if line and line not in found and _file_holds(path, quoted):
            found.add(line)
    return sorted(found)


def left(character, texts) -> list:
    """The report after forgetting, line by line."""
    quoted = _quoting(texts)
    if quoted is None:
        return ["The text is too short to be searched for elsewhere."]
    try:
        lines, listed = _records(character, quoted)
        lines += _elsewhere(quoted, listed)
    except (OSError, ValueError, sqlite3.Error) as e:
        return [f"What still holds the words could not be checked ({type(e).__name__})."]
    if not lines:
        return [f"Nothing else here holds the words. {PARAPHRASE}"]
    return ["Still holding the words:", *(f"  {line}" for line in lines), PARAPHRASE]


def rewrite(character, texts) -> str:
    """He asked for everywhere: each quoting sentence in his goals and items is replaced."""
    quoted = _quoting(texts)
    blank = sentence_blank([*texts, *(" ".join(t.split()) for t in texts)], quoted)
    goals, items = _of_his(character, quoted)
    store = get_goal_store(character)
    for goal_id in goals:
        store.rewrite(goal_id, lambda record: record.update(scrubbed(record, blank)))
        goal = store.to_dict()["goals"][goal_id]
        if goal["status"] not in _ENDED and _ONLY_FORGOTTEN.fullmatch(goal["title"]):
            controls.apply(character, "drop", goal_id, "only forgotten words were left")
    for number in items:
        inbox_store.rewrite(character, inbox_store.OPERATOR, number,
                            lambda record: record.update(scrubbed(record, blank)))
    forget_record.note(character, "rewrite", texts)
    audit_log.note("memory.rewritten", "goals and inbox", f"goals={len(goals)} items={len(items)}",
                   "operator")
    return f"Rewrote {len(goals)} goal(s) and {len(items)} inbox item(s) of yours."


def quoting_his(character, texts, work=None) -> tuple:
    """(goal ids, item numbers) that rewrite() would change."""
    quoted = _quoting(texts)
    if quoted is None:
        return [], []
    return _of_his(character, quoted, work)


def erase_goal(character, goal_id) -> str:
    """Drop one of the goals if open and erase every text in it; the words are not needed."""
    store = get_goal_store(character)
    goal = store.to_dict()["goals"].get(goal_id)
    if goal is None:
        raise ValueError(f"No goal with id '{goal_id}'.")
    if goal["status"] not in _ENDED:
        controls.apply(character, "drop", goal_id, "erased by the operator")
    store.rewrite(goal_id, _blank_goal)
    forget_record.note(character, "goal", ident=goal_id)
    audit_log.note("memory.rewritten", goal_id, "erased", "operator")
    return f"Erased the text of {goal_id}. Backups keep theirs."


def _blank_goal(goal):
    for key in ("steps", "checkpoint", "cause", "question", "worth", "desired_outcome"):
        goal.pop(key, None)
    goal.update(title=FORGOTTEN, rationale="", next_action="", completion_outcome="", blockers=[],
                history=[{key: row[key] for key in ("at", "action", "source") if key in row}
                         for row in goal.get("history") or []])


def erase_item(character, person, number) -> str:
    inbox_store.rewrite(character, person, number, lambda item: item.update(
        text=FORGOTTEN, next_step="", project="",
        history=[{**row, "changes": {}} for row in item["history"]]))
    forget_record.note(character, "item", ident=f"{person}#{number}")
    audit_log.note("memory.rewritten", "inbox item", "erased", "operator")
    return f"Erased the text of item #{number}. Backups keep theirs."
