"""Multi-turn talks as evaluation cases (#117): data in talks.json, run like the tasks."""
import json
import time
from contextlib import contextmanager
from pathlib import Path

from agents.sarah import SarahAgent
from modules.context import assemble_character_context, character_scope
from modules.evals import runner, tasks
from modules.evals.sandbox import fake_tools, isolated, require_throwaway, seed
from modules.memory import conversation
from modules.tools.tool_orchestrator import ToolOrchestrator

PATH = Path(__file__).with_name("talks.json")
PEOPLE = {"caller": runner.PERSON, "other": "discord:other"}
TURN_GAP_S = 30
OPTIONAL = {"wait_s": tasks._count, "by": lambda v: v in PEOPLE}


class Clock:
    """The conversation's time, moved by the talk instead of by waiting."""
    def __init__(self, at=None):
        self.at = time.time() if at is None else at

    def __call__(self):
        return self.at


@contextmanager
def _clocked(clock):
    before = conversation.now
    conversation.now = clock
    try:
        yield
    finally:
        conversation.now = before


def _check_turn(turn, where) -> None:
    if not isinstance(turn, dict) or not {"say", "checks"} <= turn.keys() <= {"say", "checks", *OPTIONAL}:
        raise ValueError(f"{where} needs say and checks, and may have wait_s and by")
    if not tasks._text(turn["say"]):
        raise ValueError(f"{where} says nothing")
    tasks._check_fields({k: v for k, v in turn.items() if k in OPTIONAL}, OPTIONAL, where)
    tasks._check_fields(turn["checks"], tasks.CHECKS, f"{where} checks")


def _check_talk(talk) -> None:
    if not isinstance(talk, dict) or talk.keys() != {"id", "setup", "turns"} or not tasks._text(talk["id"]):
        raise ValueError("a talk needs exactly id, setup and turns")
    where = f"talk {talk['id']!r}"
    tasks._check_fields(talk["setup"], tasks.SETUP, f"{where} setup")
    if not isinstance(talk["turns"], list) or not 2 <= len(talk["turns"]) <= 6:
        raise ValueError(f"{where} needs 2 to 6 turns")
    for number, turn in enumerate(talk["turns"], 1):
        _check_turn(turn, f"{where} turn {number}")
    if not any(turn["checks"] for turn in talk["turns"]):
        raise ValueError(f"{where} checks nothing")


def load(path=PATH) -> list[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("talks"), list):
            raise ValueError("expected schema_version 1 and a talks list")
        for talk in data["talks"]:
            _check_talk(talk)
        ids = [talk["id"] for talk in data["talks"]]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate talk id")
    except (OSError, ValueError, TypeError) as error:
        raise ValueError(f"Invalid evaluation talks {path}: {error}") from error
    return data["talks"]


async def _say(agent, recorder, turn) -> str:
    orchestrator = ToolOrchestrator(recorder, agent=agent)
    try:
        with character_scope(runner.CHARACTER, PEOPLE[turn.get("by", "caller")]):
            context = assemble_character_context(
                agent, local_model=orchestrator.local_data_allowed, request=turn["say"])
            return await orchestrator.process_request(turn["say"], system_context=context)
    except Exception as error:  # noqa: BLE001 - one broken turn is a miss, not the end of the run
        return f"Error: evaluation crashed: {type(error).__name__}"


async def _turn(agent, recorder, ran, turn) -> dict:
    raw_before, ran_before = len(recorder.raw), len(ran)
    started = time.monotonic()
    reply = await _say(agent, recorder, turn)
    seconds = time.monotonic() - started
    requested, invalid = runner._requested(recorder.raw[raw_before:])
    called = ran[ran_before:]
    return {"reply": reply, "requested": requested, "invalid": invalid, "seconds": seconds,
            "ran": [name for name, _ in called],
            "proposed": [args.get("tool") for name, args in called if name == "propose_action"]}


async def run_talk(talk, client, root, attempt=1, tokens=None, clock=None) -> list[dict]:
    """One row per turn, all in one throwaway state."""
    recorder, clock = runner._Recorder(client), clock or Clock()
    tokens, rows = [] if tokens is None else tokens, []
    with isolated(root) as state, fake_tools(talk["setup"].get("tool_results", {})) as ran, _clocked(clock):
        seed(state, talk["setup"], runner.CHARACTER, runner.PERSON)
        agent = SarahAgent()
        for number, turn in enumerate(talk["turns"], 1):
            clock.at += turn.get("wait_s", 0)
            tokens.clear()
            outcome = await _turn(agent, recorder, ran, turn)
            task = {"id": f"{talk['id']}/{number}", "group": talk["id"], "checks": turn["checks"]}
            rows.append(runner._row(task, attempt, outcome, tokens))
            clock.at += TURN_GAP_S
    return rows


async def evaluate(talks, client, root, repeat: int = 1) -> dict:
    root = require_throwaway(root)
    seen, rows = runner.count_tokens(client), []
    for attempt in range(1, repeat + 1):
        for talk in talks:
            rows += await run_talk(talk, client, root / f"{attempt}-{talk['id']}", attempt, seen)
    return {**runner.summarise(rows), "results": rows}
