"""Each store file: read, filtered for --without, checked for its types, counted and rewritten.

Databases are never copied: their rows are read and written into a new file, so nothing that was
erased can travel in free pages, and a trigger or view in a hostile file never reaches the state."""
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from modules import upgrade
from modules.memory import episode_source, episodic_memory, semantic_memory
from modules.memory.json_file_store import open_private_sqlite
from modules.snapshot import Refused, form
from modules.snapshot.parts import OPERATOR
from modules.soul.goals.goals import sound_work

DATABASES = {"semantic_memory.sqlite": (semantic_memory, "facts", "fact_id"),
             "episodes.sqlite": (episodic_memory, "episodes", "id")}
TYPES = {"INTEGER": (int,), "TEXT": (str,), "REAL": (float, int)}
JSON_KINDS = {name: (field, known, kind) for name, field, known, kind in upgrade.CHARACTER_FILES if kind}


# The kept talk passages: a table of the episodes database, a member of its own in a snapshot.
PASSAGES = "passages.jsonl"
_PASSAGE = ("character_id", "person_id", "sha256", "text", "private")


def _pointed(rows) -> set:
    return {(row.get("origin_ref"), row.get("origin_sha256")) for row in rows if row.get("origin_kind") == "talk"}


def passages_packed(path: Path, character: str, episodes: bytes) -> tuple:
    """(bytes, number) of the passages that the exported episodes point to, and no other."""
    wanted = _pointed(json.loads(line) for line in episodes.split(b"\n") if line)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='passages'").fetchone():
            return b"", 0
        found = conn.execute(f"SELECT {', '.join(_PASSAGE)} FROM passages WHERE character_id=? "
                             "ORDER BY person_id, sha256", (character,)).fetchall()
    rows = [dict(zip(_PASSAGE, row)) for row in found if (row[1], row[2]) in wanted]
    return form.to_lines(rows, _PASSAGE), len(rows)


def add_passages(path: Path, data: bytes, character: str) -> int:
    """Put a snapshot's passages into the database just built from its episodes."""
    rows = form.from_lines(data, "episodes", PASSAGES)
    if any(row["character_id"] != character or row["sha256"] != episode_source.digest(row["text"])
           for row in rows):
        raise Refused(f"{PASSAGES} holds a passage of another character, or not the one its hash names")
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        wanted = _pointed(dict(row) for row in conn.execute("SELECT * FROM episodes"))
        keys = [(row["person_id"], row["sha256"]) for row in rows]
        if len(set(keys)) != len(keys) or set(keys) - wanted:
            raise Refused(f"{PASSAGES} holds a passage twice, or one that no memory points to")
        conn.executemany(f"INSERT INTO passages ({', '.join(_PASSAGE)}) VALUES (?, ?, ?, ?, ?)",
                         [[row.get(column) for column in _PASSAGE] for row in rows])
    return len(rows)


def _others(person) -> bool:
    return person not in (None, OPERATOR)


def _build(conn, name):
    """The store's own schema, with the columns that opening it adds."""
    module, table, _ = DATABASES[name]
    conn.row_factory = sqlite3.Row
    conn.executescript(module._SCHEMA)
    semantic_memory.add_source_kind_column(conn, table)
    semantic_memory.add_local_only_column(conn, table)
    if module is episodic_memory:
        episodic_memory.add_link_columns(conn)


def _expected(name) -> tuple:
    """({(type, name)} of the schema objects, {column: SQL type})."""
    with closing(sqlite3.connect(":memory:")) as conn:
        _build(conn, name)
        objects = {(row["type"], row["name"]) for row in conn.execute("SELECT type, name FROM sqlite_master")}
        columns = {row["name"]: row["type"] for row in conn.execute(f"PRAGMA table_info({DATABASES[name][1]})")}
    return objects, columns


def rows_of(path: Path, name: str, character: str, *, sealed: bool) -> list:
    """The rows of a database whose schema holds nothing the store did not make."""
    _, table, key = DATABASES[name]
    objects, columns = _expected(name)
    uri = path.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if sealed else "")
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        found = {(kind, made): page for kind, made, page in
                 conn.execute("SELECT type, name, rootpage FROM sqlite_master")}
        if set(found) - objects or not found.get(("table", table)):
            raise Refused(f"{name} holds a trigger, view or table that does not belong there")
        present = [(row[1], row[6]) for row in conn.execute(f"PRAGMA table_xinfo({table})")]
        if any(column not in columns or hidden for column, hidden in present):
            raise Refused(f"{name} holds a column that does not belong there")
        names = [column for column, _ in present]
        cursor = conn.execute(f"SELECT {', '.join(names)} FROM {table} ORDER BY {key}")
        rows = [dict(zip(names, row)) for row in cursor]
    for row in rows:
        if row.get("character_id") != character or any(
                value is not None and type(value) not in TYPES[columns[column]] for column, value in row.items()):
            raise Refused(f"{name} holds a value of the wrong type or of another character")
    return rows


def database_bytes(name: str, rows: list) -> bytes:
    """A new database holding exactly these rows."""
    table = DATABASES[name][1]
    with TemporaryDirectory() as folder:
        path = Path(folder, name)
        with closing(open_private_sqlite(path)) as conn:
            _build(conn, name)
            with conn:
                for row in rows:
                    conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES "
                                 f"({', '.join('?' for _ in row)})", list(row.values()))
        return path.read_bytes()


def built(data: bytes, name: str, character: str, part: str) -> tuple:
    """(a new database, its number of rows) from the JSON lines of a format 2 member."""
    rows = form.from_lines(data, part, name)
    _, columns = _expected(name)
    key = DATABASES[name][2]
    if len({row[key] for row in rows}) != len(rows):
        raise Refused(f"{form.member(name)} holds the same {key} twice")
    if any(set(row) - set(columns) or row["character_id"] != character for row in rows):
        raise Refused(f"{form.member(name)} holds a row of another character or store")
    return database_bytes(name, rows), len(rows)


def _numbers(value) -> bool:
    return isinstance(value, dict) and all(
        type(number) in (int, float) and math.isfinite(number) for number in value.values())


def _records(value) -> bool:
    return isinstance(value, list) and all(isinstance(row, dict) for row in value)


def _mood(data) -> bool:
    return _numbers(data.get("needs", {})) and _numbers(data.get("drives", {}))


def _identity(data) -> bool:
    words = [*data.get("interests", []), *data.get("dislikes", [])]
    return (all(isinstance(word, str) for word in words)
            and all(isinstance(row, dict) and isinstance(row.get("opinion"), str)
                    for row in data.get("opinions", {}).values())
            and _records(data.get("relationship_notes", [])))


def _people(data) -> bool:
    return all(isinstance(person, dict) and isinstance(person.get("display_name"), str)
               and _records(person.get("relationship_notes")) and _records(person.get("provenance"))
               and isinstance(person.get("preferences"), dict)
               and isinstance(person.get("consent_boundaries"), dict)
               and all(row.get("section") in ("preferences", "consent_boundaries", "name") and row.get("key")
                       and row.get("id")
                       for row in person.get("waiting", []))
               for person in data.get("people", {}).values())


def _goals(data) -> bool:
    goals = data.get("goals")
    return isinstance(goals, dict) and all(
        isinstance(goal, dict) and isinstance(goal.get("title"), str) and _records(goal.get("history"))
        and sound_work(goal)
        for goal in goals.values())


# What the stores' own loaders let through and would only trip over later.
SHAPES = {"goals.json": _goals,
          "mental_state.json": _mood, "identity_state.json": _identity, "person_profiles.json": _people,
          "history.json": _records, "reflection_log.json": lambda data: _records(data.get("entries")),
          "lessons.json": lambda data: _records(data.get("subjects"))}


def parse(raw: bytes, name: str, growth) -> object:
    """The JSON of a store file, at a version and of the types this code knows."""
    try:
        data = json.loads(raw.decode("utf-8"))
        if name == growth.path_of("sarah").name:
            if growth._checked(data)["history"] != data["history"]:
                raise Refused(f"{name} holds a change that is not valid")
            return data
        field, known, kind = JSON_KINDS.get(name, (None, None, dict))
        if type(data) is not kind:
            raise Refused(f"{name} holds the wrong type")
        version = data.get(field) if field else None
        if type(version) is int and known is not None and version > known:
            raise Refused(f"{name} was written by a newer S.A.R.A.H; update this installation first")
        if version is not None and version != known:
            raise Refused(f"{name} has a version this code does not know")
        if not SHAPES.get(name, lambda data: True)(data):
            raise Refused(f"{name} holds a value of the wrong type")
    except Refused:
        raise
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
        raise Refused(f"{name} is not readable or holds a value of the wrong type") from None
    return data


def _without_people(name: str, data) -> bool:
    """Drop what is about other people from one JSON store; True when something went."""
    before = json.dumps(data)
    if name == "identity_state.json":
        data.pop("relationship_notes", None)
        data.pop("note_history", None)
    elif name == "inbox.json":
        data["people"] = {who: box for who, box in data["people"].items() if not _others(who)}
    elif name == "goals.json":
        data["goals"] = {key: goal for key, goal in data["goals"].items() if not _others(goal.get("person_id"))}
    return json.dumps(data) != before


def count(name: str, data) -> int:
    if name == "identity_state.json":
        return sum(len(data.get(key, ())) for key in
                   ("opinions", "interests", "dislikes", "relationship_notes", "goals"))
    if name == "inbox.json":
        return sum(len(box["items"]) for box in data["people"].values())
    keys = {"mental_state.json": "needs", "person_profiles.json": "people", "reflection_log.json": "entries",
            "lessons.json": "subjects", "goals.json": "goals", "inner_world.json": "history",
            "forgotten.json": "entries"}
    if name in keys:
        return len(data.get(keys[name], ()))
    return len(data["history"] if isinstance(data, dict) and "shifts" in data else data)


def packed(path: Path, name: str, part: str, character: str, left: set, growth) -> tuple:
    """(bytes to put in, number of records, old fields left out) of one live store file."""
    if name in DATABASES:
        rows = rows_of(path, name, character, sealed=False)
        if "people" in left:
            rows = [row for row in rows if not _others(row.get("person_id"))]
        for row in rows:  # where a file is on this computer means nothing on another
            if row.get("origin_kind") == "file":
                row.update({key: None for key in ("origin_kind", "origin_ref", "origin_sha256")})
        return form.to_lines(rows, _expected(name)[1]), len(rows), []
    raw = path.read_bytes()
    data = parse(raw, name, growth)
    dropped = form.drop_unknown(data, part, name)
    if "people" in left and _without_people(name, data) or dropped:
        raw = json.dumps(data, indent=2).encode()
    return raw, count(name, data), dropped
