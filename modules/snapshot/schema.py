"""The JSON Schemas of schemas/*.json and a validator for the part of JSON Schema they use:
type, properties, required, additionalProperties, items, $ref into $defs.

A file is always checked against the schema of this code, never against the one inside it."""
from functools import cache
import json
import math
from pathlib import Path

FOLDER = Path(__file__).with_name("schemas")

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: type(v) is int,
    "number": lambda v: type(v) is int or type(v) is float and math.isfinite(v),
    "boolean": lambda v: type(v) is bool,
    "null": lambda v: v is None,
}


@cache
def text(part: str) -> bytes:
    return (FOLDER / f"{part}.json").read_bytes()


def of(part: str, name: str) -> tuple:
    """(schema, its $defs) for one store file of a part."""
    whole = json.loads(text(part))
    defs = whole.get("$defs", {})
    return defs.get(name, whole), defs


def problem(value, schema: dict, defs: dict, at: str = "") -> str | None:
    """Why the value does not fit, or None. The words never quote a value or a map key."""
    if "$ref" in schema:
        schema = defs[schema["$ref"].rsplit("/", 1)[-1]]
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if kinds and not any(_TYPES[kind](value) for kind in kinds):
        return f"{at or 'it'} has the wrong type"
    if isinstance(value, dict):
        return _object(value, schema, defs, at)
    if isinstance(value, list) and "items" in schema:
        for item in value:
            if found := problem(item, schema["items"], defs, f"{at}[]"):
                return found
    return None


def _object(value, schema, defs, at):
    if missing := [key for key in schema.get("required", ()) if key not in value]:
        return f"{at or 'it'} lacks {missing[0]}"
    known, other = schema.get("properties", {}), schema.get("additionalProperties", True)
    for key, item in value.items():
        rule = known.get(key, other)
        if rule is False:
            return f"{at or 'it'} has an unknown field {key[:40]!r}"
        if isinstance(rule, dict):
            if found := problem(item, rule, defs, f"{at}.{key if key in known else '*'}"):
                return found
    return None
