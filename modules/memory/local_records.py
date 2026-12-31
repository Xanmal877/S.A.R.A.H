"""The operator's view of every record marked `local_only` (#115), and the only way
to clear one (`sarah_ctl.py local-only`). No model tool reaches this.

Each store is one row of STORES: a walker that yields (id, text, unmark) for its
marked records and saves what `unmark` changed when it finishes. The journal, goal
checkpoints and conversation turns are withheld by who wrote them and need no row."""
from contextlib import closing, contextmanager
import sys

from modules.inbox import store as inbox
from modules.memory import local_mark
from modules.memory.change_history import ChangeHistory
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.json_file_store import edit_json, locked_json, write_json_atomic
from modules.memory.persistent_memory import PersistentMemory
from modules.memory.semantic_memory import get_semantic_store
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.experience import lessons
from modules.soul.goals.goals import get_goal_store, is_marked
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store

FIELD = local_mark.FIELD


def _row(key, text, record, field=FIELD):
    return str(key), text, lambda: record.pop(field, None)


@contextmanager
def _table(store, table, key, columns):
    with closing(store._connect()) as conn:
        rows = conn.execute(f"SELECT {key}, {columns} FROM {table} WHERE local_only=1 "
                            f"AND character_id=?", (store.character_id,)).fetchall()
        with conn:
            yield [(str(row[0]), " ".join(map(str, tuple(row)[1:])), lambda key_=row[0]: conn.execute(
                f"UPDATE {table} SET local_only=NULL WHERE {key}=?", (key_,))) for row in rows]


def _facts(character):
    return _table(get_semantic_store(character), "facts", "fact_id", "topic, value")


def _episodes(character):
    return _table(get_episodic_store(character), "episodes", "id", "content")


@contextmanager
def _memories(character):
    memory = PersistentMemory(character_id=character)
    yield [(key, f"{key}: {memory.retrieve(key, '')}", lambda key_=key: memory.clear_mark(key_))
           for key in memory.marked()]


@contextmanager
def _changes(character):
    with edit_json(ChangeHistory(character_id=character).history_path, []) as entries:
        yield [_row(e["timestamp"], f"{e['request']} | {e['action']} | {e['result']}", e)
               for e in entries if e.get(FIELD)]


@contextmanager
def _goals(character):
    store = get_goal_store(character)
    with locked_json(store.storage_path):
        goals = store._load()
        yield [(gid, g["title"], lambda g_=g: (g_.pop(FIELD, None), g_.get("checkpoint", {}).pop(FIELD, None)))
               for gid, g in goals.items() if is_marked(g)]
        store._save(goals)


@contextmanager
def _opinions(character):
    with get_identity_state(character)._edit() as state:
        rows = list(state["opinions"].items())
        rows += [(f"waiting|{row['id']}", row) for row in state.get("waiting", [])]
        rows += [(f"history|{topic}|{row['ended_at']}", row)
                 for topic, past in state.get("history", {}).items() for row in past]
        yield [_row(key, f"{row.get('topic', key)}: {row['opinion']}", row)
               for key, row in rows if row.get(FIELD)]


def _listed(field):
    @contextmanager
    def walk(character):
        with get_identity_state(character)._edit() as state:
            marks = state.get(FIELD, {}).get(field, [])
            yield [(value, value, lambda value_=value: marks.remove(value_)) for value in list(marks)]
    return walk


@contextmanager
def _notes(character):
    with get_identity_state(character)._edit() as state:
        rows = state["relationship_notes"] + state["goals"]
        rows += [row for past in state.get("note_history", {}).values() for row in past]
        yield [_row(row.get("ended_at") or row.get("timestamp") or row.get("created_at"),
                    row.get("note") or row.get("goal"), row)
               for row in rows if row.get(FIELD)]


def _profile_rows(person, profile):
    if profile.get(FIELD):
        yield _row(f"{person}|profile", "profile", profile)
    if profile.get("name_local_only"):
        yield _row(f"{person}|name", profile["display_name"], profile, "name_local_only")
    for note in profile["relationship_notes"]:
        if note.get(FIELD):
            yield _row(f"{person}|note|{note['recorded_at']}", note["note"], note)
    for field in ("preferences", "consent_boundaries"):
        for key, row in profile[field].items():
            if row.get(FIELD):
                yield _row(f"{person}|{field}|{key}", f"{key} = {row['value']}", row)


@contextmanager
def _profiles(character):
    store = get_person_profile_store(character)
    with edit_json(store.storage_path, {"version": store._version, "people": {}}) as state:
        yield [row for person, profile in state["people"].items() for row in _profile_rows(person, profile)]


@contextmanager
def _inbox(character):
    path = inbox.path_for(character)
    with locked_json(path):
        data = inbox.read(character)
        rows = [_row(f"{person}|{item['id']}", item["text"], item)
                for person, box in data["people"].items() for item in box["items"] if item.get(FIELD)]
        yield rows
        if rows:
            write_json_atomic(path, data)


@contextmanager
def _proposals(character):
    store = get_action_proposal_store(character)
    with store._transaction():
        yield [_row(pid, f"{e['tool']} {e['args']} {e['rationale']}", e)
               for pid, e in store._proposals.items() if e.get(FIELD)]
        store._save()


@contextmanager
def _lessons(character):
    with lessons._edit(character) as data:
        yield [_row(f"{r['tool']}|{r['subject']}", f"{r['tool']} {r['subject']}", r)
               for r in data["subjects"] if r.get(FIELD)]


STORES = {
    "facts": _facts, "episodes": _episodes, "memories": _memories, "changes": _changes,
    "goals": _goals, "opinions": _opinions, "interests": _listed("interests"),
    "dislikes": _listed("dislikes"), "notes": _notes, "profiles": _profiles, "inbox": _inbox,
    "proposals": _proposals, "lessons": _lessons,
}


def listing(character: str) -> list:
    """(store, id, text) of every marked record."""
    found = []
    for name, walk in STORES.items():
        with walk(character) as rows:
            found += [(name, key, text) for key, text, _ in rows]
    return found


def clear(character: str, store: str, key: str) -> bool:
    """Let a cloud model see one record again. False when there is no such marked record."""
    if store not in STORES:
        return False
    with STORES[store](character) as rows:
        unmark = next((unmark for found, _, unmark in rows if found == key), None)
        if unmark:
            unmark()
    return unmark is not None


def _cmd_list(args) -> int:
    found = listing(args.character)
    for name, key, text in found:
        print(f"{name}  {key}  {' '.join(str(text).split())[:200]}")
    if not found:
        print("Nothing is kept local.")
    return 0


def _cmd_clear(args) -> int:
    if clear(args.character, args.store, args.id):
        print(f"Cleared: a cloud model may now be shown {args.store} {args.id}.")
        return 0
    print(f"Nothing cleared: no marked record '{args.id}' in '{args.store}'.", file=sys.stderr)
    return 1


def add_local_only_commands(sub):
    parser = sub.add_parser("local-only", help="records kept from cloud models, and clearing the mark")
    actions = parser.add_subparsers(dest="local_only_command", required=True)
    actions.add_parser("list", help="every marked record").set_defaults(func=_cmd_list)
    one = actions.add_parser("clear", help="let a cloud model see one record")
    one.add_argument("store", choices=sorted(STORES))
    one.add_argument("id")
    one.set_defaults(func=_cmd_clear)
