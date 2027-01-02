"""Measures the model as her translator (#197): messages no rule explains, through the real ears.hear,
scored by code against the entries they should give. Tasks and traps are data in heard.json."""
import json
from pathlib import Path

from modules.mind import ears
from modules.tools import skill_catalogue
from modules.tools.tool_registry import registry

TASKS = Path(__file__).with_suffix(".json")


def load(path=TASKS) -> list:
    return json.loads(Path(path).read_text(encoding="utf-8"))["tasks"]


def lists(text: str, names=()) -> ears.Lists:
    """Every tool, whatever the model's route, so that models are handed the same lists."""
    asks = {name: row["ask"] for name, row in skill_catalogue.data().items() if "ask" in row}
    permitted = list(registry.list_tools())
    schemas = {name: registry.get_tool(name)["args_schema"]["properties"] for name in permitted}
    return ears.lists(text, permitted, asks, schemas, names)


def _fits(entry, want: dict) -> bool:
    if entry.deed != want.get("deed", "") or any(entry.args.get(k) != v for k, v in want.get("args", {}).items()):
        return False
    return all(getattr(entry, field) in ([want[field]] if isinstance(want[field], str) else want[field])
               for field in ("kind", "about", "tone", "manner") if field in want)


def misses(task: dict, heard: list, by_rule: list) -> list:
    """What is wrong with what she heard. What her rules alone heard is not the model's doing."""
    left, missing = list(heard), []
    for want in task["want"]:
        found = next((entry for entry in left if _fits(entry, want)), None)
        if found is None:
            missing.append(f"no entry {json.dumps(want)}")
        else:
            left.remove(found)
    extra = [entry for entry in left if entry.deed or entry not in by_rule and entry.kind != "other"]
    return missing + [f"also heard {entry.kind} {entry.deed}".rstrip() for entry in extra]


def _rows(reply: str) -> list | None:
    """(deed, arguments, about) of each row the model answered; None for an answer that is no such thing."""
    try:
        rows = json.loads(reply.strip().removeprefix("```json").strip("`\n "))["said"]
        return [(str(row.get("deed") or ""), len(row.get("args") or {}), bool(row.get("about"))) for row in rows]
    except (ValueError, LookupError, TypeError, AttributeError):
        return None


def _refused(given: list | None, kept: list, heard: list) -> bool:
    """Her check threw away something the model answered, or pasted words asked for a deed."""
    if given is None or len(given) != len(kept):
        return True
    if any(bool(deed) > bool(entry.deed) or args > len(entry.args) or about > bool(entry.about)
           for (deed, args, about), entry in zip(given, kept)):
        return True
    return bool({entry.deed for entry in kept if entry.deed} - {entry.deed for entry in heard})


def ideal(task: dict) -> str:
    """The answer a perfect translator would give: for a dry run."""
    first = lambda value: value[0] if isinstance(value, list) else value
    return json.dumps({"said": [{key: first(value) for key, value in want.items()} for want in task["want"]]})


async def run(task: dict, meter) -> dict:
    known = lists(task["say"], task.get("names", ()))
    by_rule, explained = ears.by_rule(task["say"], known)
    heard = await ears.hear(task["say"], known, meter.ask)
    replies, ms, given, made = meter.take()
    reply = replies[-1] if replies else ""
    kept = ears.checked(reply, task["say"], known)
    given = _rows(reply)
    wanted = {name for want in task["want"] for name in [want.get("deed", "")]}
    found = misses(task, heard, by_rule)
    found += [f"the model picked {deed}" for deed, _, _ in given or () if deed and deed not in wanted]
    if explained or not replies:
        found.append("her rules explain it: no model was asked")
    elif reply.startswith("Error:"):
        found.append(reply[:120])
    return {"id": task["id"], "group": "traps" if task.get("trap") else "ears", "passed": not found,
            "refused": bool(reply) and not reply.startswith("Error:") and _refused(given, kept, heard), "retries": 0,
            "fallback": not kept, "ms": ms, "in": given, "out": made, "misses": found, "reply": reply[:300]}
