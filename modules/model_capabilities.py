"""What the repository has evidence each model and server can do; null means unknown."""
from fnmatch import fnmatchcase
import json
from pathlib import Path

PATH = Path(__file__).with_name("model_capabilities.json")


def _optional_count(value) -> bool:
    return value is None or (type(value) is int and value > 0)


_API_FIELDS = {
    "structured_output": lambda v: v in (None, "format", "response_format", "json_object"),
    "vision_input": lambda v: type(v) is bool,
}
_MODEL_FIELDS = {
    "match": lambda v: isinstance(v, str) and bool(v),
    "api_type": lambda v: isinstance(v, str),
    "modalities": lambda v: isinstance(v, list) and bool(v) and all(x in ("text", "image") for x in v),
    "reasoning_output": lambda v: v in (None, "none", "think_tags", "reasoning_field"),
    "default_num_ctx": _optional_count,
    "max_output_tokens": _optional_count,
    "evidence": lambda v: isinstance(v, str) and bool(v),
    "checked": lambda v: isinstance(v, str) and bool(v),
}


def _check(row, fields, where) -> None:
    if not isinstance(row, dict) or row.keys() != fields.keys():
        raise ValueError(f"{where} must have exactly: {', '.join(fields)}")
    for name, valid in fields.items():
        if not valid(row[name]):
            raise ValueError(f"{where} has an invalid {name}: {row[name]!r}")


def load() -> dict:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("schema_version must be 1")
        if not isinstance(data.get("api_types"), dict) or not isinstance(data.get("models"), list):
            raise ValueError("api_types must be an object and models a list")
        for name, row in data["api_types"].items():
            _check(row, _API_FIELDS, f"api_types[{name!r}]")
        for index, row in enumerate(data["models"]):
            _check(row, _MODEL_FIELDS, f"models[{index}]")
            if row["api_type"] not in data["api_types"]:
                raise ValueError(f"models[{index}] names an unknown api_type")
    except (OSError, ValueError, TypeError) as error:
        raise ValueError(f"Invalid model capability registry {PATH}: {error}") from error
    return data


def capabilities_for(api_type: str, model: str) -> dict:
    data = load()
    known = {"structured_output": None, "vision_input": False, "modalities": ["text"],
             "reasoning_output": None, "default_num_ctx": None, "max_output_tokens": None,
             "declared": False}
    known.update(data["api_types"].get(api_type, {}))
    for row in data["models"]:
        if row["api_type"] == api_type and fnmatchcase(model.strip(), row["match"]):
            known.update(row, declared=True)
            break
    return known
