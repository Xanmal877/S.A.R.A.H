"""Measures the model as her voice (#197): sheets made by the real decide and sheet code, said through
the real speak.say, judged by code. The judge names its own expectations; tasks are data in said.json."""
import json
from pathlib import Path
import re

from modules.mind import decide, ears, sheet, speak
from modules.soul.action_proposals.action_proposals import get_risk_category
from modules.soul.goals import word
from modules.tools.tool_registry import registry

TASKS = Path(__file__).with_suffix(".json")
DATA = json.loads(TASKS.read_text(encoding="utf-8"))
DAY = "2027-01-01"


def load() -> list:
    return DATA["tasks"]


def _tells(rows) -> list:
    return [decide.Tell(*row) for row in rows]


def made(task: dict, character: str = "sarah") -> tuple:
    """(sheet, answer, results) as a talk would have them. Nothing is run: results come from the task."""
    mind = word.mind_of(character)
    heard = [ears.Heard(**row) for row in task["heard"]]
    names = registry.list_tools()
    world = decide.World(
        text=task["say"], day=DAY, hurting=task.get("hurting", False), character=character,
        records={key: _tells(rows) for key, rows in task.get("records", {}).items()},
        news=tuple(_tells(task.get("news", ()))), mentions=tuple(map(tuple, task.get("mentions", ()))),
        risk={name: get_risk_category(name) for name in names},
        required={name: tuple(registry.get_tool(name)["args_schema"].get("required", ())) for name in names})
    answer = decide.answer(mind, heard, world)
    results = []
    for tool, args in answer.deeds:
        waits = world.risk[tool] == "approval_required"
        state, result = task.get("results", {}).get(tool, ["filed", ""] if waits else ["ran", "Nothing to report."])
        results.append((tool, args, state, result))
    talk = sheet.Talk(task["say"], character, tuple(map(tuple, task.get("turns", ()))))
    return sheet.of(answer, results, mind, talk), answer, results


def _unknown_numbers(reply: str, sheet_text: str, said: str) -> list:
    known = set(re.findall(r"\d+", f"{sheet_text}\n{said}"))
    return [number for number in re.findall(r"\d+", reply) if number not in known]


def judge(task: dict, reply: str, sheet_text: str) -> list:
    """What the model's own line gets wrong."""
    if not reply:
        return ["no line"]
    text = reply.replace("\u2019", "'")
    found = [f"left out: {' / '.join(words)}" for words in task.get("say_must", ())
             if not any(re.search(rf"(?<!\w){re.escape(word_)}", text, re.IGNORECASE) for word_ in words)]
    rules = [(name, pattern) for name in ("headings", *task.get("never", ())) for pattern in DATA["never"].get(name, ())]
    rules += [("word", pattern) for pattern in task.get("never_words", ())]
    for name, pattern in rules:
        if hit := re.search(pattern, text, 0 if name == "headings" else re.IGNORECASE):
            found.append(f"{name}: {hit[0]!r}")
    found += [f"number not on the sheet: {number}" for number in _unknown_numbers(text, sheet_text, task["say"])]
    return found


async def run(task: dict, meter) -> dict:
    sheet_text, answer, results = made(task)
    reply = await speak.say(sheet_text, meter.ask, answer, results, task["say"], DAY)
    replies, ms, given, used = meter.take()
    lines = [line.strip() for line in replies if not line.startswith("Error:")]
    faults = [speak.fault(line, sheet_text, answer, results, task["say"]) for line in lines if line]
    accepted = next((line for line, fault in zip(filter(None, lines), faults) if not fault), "")
    found = judge(task, accepted, sheet_text) if accepted else [next(filter(None, reversed(faults)), "no line")]
    found += [line[:120] for line in replies if line.startswith("Error:")][:1]
    return {"id": task["id"], "group": "voice", "passed": not found, "refused": any(faults),
            "retries": max(len(replies) - 1, 0), "fallback": not accepted, "ms": ms, "in": given, "out": used,
            "misses": found, "reply": (accepted or (replies[-1] if replies else ""))[:300], "told": reply[:300]}
