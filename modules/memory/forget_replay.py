"""Apply every recorded forgetting to a state root that a restore or an import is about to take in.

It runs as a child whose state root is that folder, through the functions that forgot the first
time. Nothing recorded after a forgetting is touched: what he says again is new."""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

from modules.inbox import store as inbox_store
from modules.memory import forget_left, forget_person, forget_record
from modules.memory.conversation import forget_conversation
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.forget_quotes import FORGOTTEN, erase_quotes
from modules.memory.json_file_store import state_root
from modules.memory.semantic_memory import get_semantic_store
from modules.memory.sqlite_reader import read_rows
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state import owner as identity_owner
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store

TIMEOUT_S = 120
_TIMES = ("recorded_at", "created_at", "created", "updated_at", "at")
_REASON = "forgotten before this was restored"
_COLUMNS = {"semantic_memory.sqlite": ("facts", "value, metadata_json, created_at"),
            "episodes.sqlite": ("episodes", "content, metadata_json, recorded_at")}


def apply(root: Path) -> int:
    """How many recorded forgettings found something to forget under `root`; ValueError when one
    could not be applied, and then `root` must not be used."""
    if not any((root / "state").glob(f"*/{forget_record.FILE}")):
        return 0
    try:
        child = subprocess.run(
            [sys.executable, "-B", "-m", __spec__.name], cwd=Path(__file__).resolve().parents[2],
            env={**os.environ, "SARAH_STATE_DIR": str(root), "HOME": str(root)},
            capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise ValueError("what was forgotten could not be applied in time; nothing changed") from None
    if child.returncode:
        why = (child.stdout.strip().splitlines() or ["no report"])[-1]
        raise ValueError(f"what was forgotten could not be applied ({why[:80]}); nothing changed")
    return json.loads(child.stdout.strip().splitlines()[-1])["applied"]


def _later(stamp, at: str) -> bool:
    """Whether a record's time, ISO text or epoch seconds, is after the forgetting."""
    if isinstance(stamp, (int, float)):
        return stamp > datetime.fromisoformat(at).timestamp()
    try:
        return datetime.fromisoformat(stamp).replace(tzinfo=None) > datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return False


def _old_texts(value, at: str):
    """Every text of a JSON value, leaving out records made after the forgetting."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _old_texts(item, at)
    elif isinstance(value, dict) and not any(_later(value.get(key), at) for key in _TIMES):
        for key, item in value.items():
            yield key
            yield from _old_texts(item, at)


def _documents(character):
    """What can hold a copy. His goals and inbox are his work and are not among them."""
    folder = state_root() / "state" / character
    skipped = (forget_record.FILE, inbox_store.path_for(character).name, "goals.json")
    for path in sorted(folder.glob("*.json")):
        if path.name not in skipped:
            yield json.loads(path.read_text(encoding="utf-8"))
    yield [goal for goal in get_goal_store(character).to_dict()["goals"].values() if goal.get("origin") == "self"]
    for name, (table, columns) in _COLUMNS.items():
        yield [dict(row) for row in read_rows(
            folder / name, f"SELECT {columns} FROM {table} WHERE character_id=?", [character], strict=True)]
    yield [row["text"] for row in _passages(folder / "episodes.sqlite", character)]
    if (state_root() / "place.json").is_file():
        yield json.loads((state_root() / "place.json").read_text(encoding="utf-8"))


def _passages(path, character) -> list:
    if not read_rows(path, "SELECT 1 FROM sqlite_master WHERE name=?", ["passages"], strict=True):
        return []
    return read_rows(path, "SELECT text FROM passages WHERE character_id=?", [character], strict=True)


def _copies(character, entry) -> set:
    return {piece for document in _documents(character) for text in _old_texts(document, entry["at"])
            for piece in forget_record.spans(entry, text)}


def _primary(character, entry) -> tuple:
    """(ids recorded before the forgetting, their texts, whether the words were told again since)."""
    if entry["kind"] == "fact":
        store = get_semantic_store(character)
        query = ("SELECT fact_id AS id, value AS text, created_at AS at FROM facts WHERE character_id=? "
                 "AND status!='forgotten'")
    else:
        store = get_episodic_store(character)
        query = "SELECT id, content AS text, recorded_at AS at FROM episodes WHERE character_id=?"
    rows = [row for row in read_rows(store.storage_path, query, [character], strict=True)
            if forget_record.matches(entry, row["text"])]
    old = [row for row in rows if not _later(row["at"], entry["at"])]
    return [row["id"] for row in old], [row["text"] for row in old], len(old) < len(rows)


def _words(character, entry) -> bool:
    """A forgotten fact or memory: the record itself, then every copy of its words."""
    ids, texts, told_again = _primary(character, entry)
    for number in ids:
        if entry["kind"] == "fact":
            get_semantic_store(character).forget_fact(number, _REASON)
        else:
            texts += get_semantic_store(character).forget_episode_facts(number, _REASON)
            get_episodic_store(character).forget_episode(number, _REASON)
    if told_again:
        return bool(ids)
    copies = _copies(character, entry)
    erase_quotes(character, [*texts, *copies])
    return bool(ids or copies)


def _rewrite(character, entry) -> bool:
    """"Everywhere": the sentences of his goals and items that quote the words."""
    work = forget_left.his_work(character)
    texts = list({piece for rows in work for _, strings in rows for text in strings
                  for piece in forget_record.spans(entry, text)})
    if not any(forget_left.quoting_his(character, texts, work)):
        return False
    forget_left.rewrite(character, texts)
    return True


def _goal(character, entry) -> bool:
    goal = get_goal_store(character).to_dict()["goals"].get(entry["id"])
    if not goal or goal["title"] == FORGOTTEN or _later(goal.get("created_at"), entry["at"]):
        return False
    forget_left.erase_goal(character, entry["id"])
    return True


def _item(character, entry) -> bool:
    person, _, number = entry["id"].rpartition("#")
    box = inbox_store.read(character)["people"].get(person, {})
    item = next((row for row in box.get("items", []) if str(row["id"]) == number), None)
    if not item or item["text"] == FORGOTTEN or _later(item.get("created"), entry["at"]):
        return False
    forget_left.erase_item(character, person, int(number))
    return True


def _conversation(character, entry) -> bool:
    person, at = entry["id"], entry["at"]
    old = [row["id"] for row in get_episodic_store(character).linked()
           if row["origin_kind"] == "talk" and person in (None, row["origin_ref"])
           and not _later(row["recorded_at"], at)]
    get_episodic_store(character).drop_sources(old)
    removed = forget_conversation(character, person, before=datetime.fromisoformat(at).timestamp())
    return bool(old or removed)


def _person(character, entry) -> bool:
    person, at = entry["id"], entry["at"]
    profile = get_person_profile_store(character).get_profile(person)
    rows = (profile or {}).get("provenance") or []
    if rows and all(_later(row.get("at") or row.get("recorded_at"), at) for row in rows):
        return False  # a profile made since then: she met them again
    names = [name for name in forget_person.names_of(character, person) if forget_record.matches(entry, name)]
    return any(forget_person.forget(character, person, names, before=at).values())


def _expiry(character, entry) -> bool:
    what, _, cutoff = entry["id"].partition(" ")
    if what == "episodes":
        return bool(get_episodic_store(character).forget_before(cutoff, _REASON))
    return bool(get_semantic_store(character).forget_old_revisions(cutoff, _REASON))


def _identity(character, entry) -> bool:
    field, state = entry["id"], get_identity_state(character).to_dict()
    if field == "note":
        held = {row.get("id"): row.get("timestamp") for row in state.get("relationship_notes", [])}
    elif field == "opinion":
        held = {name: row.get("updated_at") for name, row in state.get("opinions", {}).items()}
    else:
        listed = identity_owner.FIELDS[field]
        added = state.get("added", {}).get(listed, {})
        held = {name: added.get(name, {}).get("at") for name in state.get(listed, [])}
    old = [name for name, at in held.items()
           if name and forget_record.matches(entry, name) and not _later(at, entry["at"])]
    for name in old:
        identity_owner.change(character, "remove", name, field=field, reason=_REASON)
    return bool(old)


def _note(character, entry) -> bool:
    return bool(get_person_profile_store(character).change_note(entry["id"], None))


_APPLY = {"fact": _words, "episode": _words, "rewrite": _rewrite, "goal": _goal, "item": _item,
          "conversation": _conversation, "person": _person, "expiry": _expiry, "identity": _identity,
          "note": _note}


def main() -> int:
    forget_record.replaying = True
    applied = 0
    try:
        for folder in sorted((state_root() / "state").iterdir()):
            for entry in forget_record.read(folder / forget_record.FILE):
                applied += _APPLY[entry["kind"]](folder.name, entry)
    except Exception as e:  # noqa: BLE001 - the words must not reach the report
        print(type(e).__name__)
        return 1
    print(json.dumps({"applied": applied}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
