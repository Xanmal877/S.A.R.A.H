"""What format 2 adds: databases as JSON lines, a schema per part and a README inside the file."""
import json

from modules.snapshot import Refused, schema

FORMAT = 2
README = "README.txt"
MAX_LINE = 8 * 1024 * 1024
_LINED = {f"{store}.sqlite": f"{store}.jsonl" for store in ("semantic_memory", "episodes")}
_STORED = {member: store for store, member in _LINED.items()}
_INTRO = """S.A.R.A.H snapshot, format 2. Everything is plain text in a tar file.

state/<character>/ holds what she is, one JSON file per store. A .jsonl file has one JSON row per line.
schema/<part>.schema.json describes the files of a part. It is for reading; an import checks the file
against the schemas of its own code. MANIFEST.json lists every file with its size and SHA-256.

The parts in this file:
"""


def member(store: str) -> str:
    """The name a store file has inside the snapshot."""
    return _LINED.get(store, store)


def stored(name: str) -> str:
    """The store file, or its path, that a member of the snapshot becomes."""
    folder, slash, last = name.rpartition("/")
    return folder + slash + _STORED.get(last, last)


def table(files: dict) -> dict:
    """Member name -> part, from parts.table()."""
    return {member(name): part for name, part in files.items()}


def docs(included: list) -> dict:
    """{member name: bytes} of the README and the schemas of these parts."""
    lines = [f"  {part}: {json.loads(schema.text(part))['description']}" for part in included]
    made = {README: (_INTRO + "\n".join(lines) + "\n").encode()}
    made.update({doc_name(part): schema.text(part) for part in included})
    return made


def doc_name(part: str) -> str:
    return f"schema/{part}.schema.json"


def fits(value, part: str, store: str, where: str):
    if found := schema.problem(value, *schema.of(part, store)):
        raise Refused(f"{where} does not fit its schema: {found}")


def drop_unknown(value, part: str, store: str) -> list:
    """Take out what the schema of this code does not know; returns the names. Older or other
    programs left such fields, and a snapshot says what it left out."""
    return sorted(set(_drop(value, *schema.of(part, store), "")))


def _drop(value, rules: dict, defs: dict, at: str):
    if "$ref" in rules:
        rules = defs[rules["$ref"].rsplit("/", 1)[-1]]
    if isinstance(value, dict):
        known, other = rules.get("properties", {}), rules.get("additionalProperties", True)
        for key in list(value):
            rule = known.get(key, other)
            if rule is False:
                del value[key]
                yield f"{at}{key[:40]}"
            elif isinstance(rule, dict):
                yield from _drop(value[key], rule, defs, f"{at}{key if key in known else '*'}.")
    elif isinstance(value, list) and "items" in rules:
        for item in value:
            yield from _drop(item, rules["items"], defs, at)


def to_lines(rows: list, columns) -> bytes:
    """One row per line, every column of the store, in the store's order."""
    return "".join(json.dumps({column: row.get(column) for column in columns}, ensure_ascii=False,
                              allow_nan=False) + "\n" for row in rows).encode()


def from_lines(data: bytes, part: str, store: str) -> list:
    """The rows of a .jsonl member, each checked against the schema."""
    name = member(store)
    *lines, rest = data.split(b"\n")
    if rest:
        raise Refused(f"{name} is cut off")
    rows = []
    for number, line in enumerate(lines, 1):
        if len(line) > MAX_LINE:
            raise Refused(f"line {number} of {name} is too long")
        try:
            row = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            raise Refused(f"line {number} of {name} is not JSON") from None
        if not isinstance(row, dict):
            raise Refused(f"line {number} of {name} is not a row")
        fits(row, part, store, f"line {number} of {name}")
        rows.append(row)
    return rows
