"""Unattended rounds as the daemon runs them: the real state machine, fake tools, made-up state (#129)."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import time

from agents.sarah import SarahAgent
from modules.evals import runner, tasks
from modules.evals.checks import misses
from modules.evals.sandbox import fake_tools, isolated, require_throwaway, seed
from modules.inbox import store as inbox
from modules.memory.conversation import record_turn
from modules.reflection import reasons
from modules.soul.goals import own_goals
from modules.soul.goals.goals import get_goal_store
from modules.soul.reflection_log.reflection_log import ENTRY_AUTONOMOUS, get_reflection_log_store

PATH = Path(__file__).with_name("rounds.json")
CHECKS = {**tasks.CHECKS, "asks": lambda v: isinstance(v, bool)}
SETUP = ("events", "due", "home", "home_goal", "thought_recently", "tool_results", "needs", "said")


def load(path=PATH) -> list[dict]:
    try:
        cases = json.loads(Path(path).read_text(encoding="utf-8"))["cases"]
        for case in cases:
            if case.keys() != {"id", "setup", "checks"} or not case["setup"].keys() <= set(SETUP):
                raise ValueError(f"case {case.get('id')!r} needs id, a known setup and checks")
            tasks._check_fields(case["checks"], CHECKS, f"case {case['id']!r} checks")
            if "asks" not in case["checks"]:
                raise ValueError(f"case {case['id']!r} does not say whether it asks")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"Invalid evaluation rounds {path}: {error}") from error
    return cases


def _seed(root: Path, setup: dict) -> None:
    seed(root, {key: setup[key] for key in ("home",) if key in setup}, runner.CHARACTER, runner.PERSON)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    for text in setup.get("due", ()):
        inbox.add(runner.CHARACTER, runner.PERSON, text, source="operator", due=yesterday)
    if goal := setup.get("home_goal"):
        fields = own_goals.new_fields(own_goals.HOME_TEMPLATE, datetime.now(),
                                      {"kind": "home", "subject": goal["action"], "since": 600.0})
        fields["title"] = own_goals.HOME_TEMPLATE["title"].format(subject=goal["label"])
        get_goal_store(runner.CHARACTER).create_chosen(lambda goals: fields)
    for user, reply in setup.get("said", ()):
        record_turn(runner.CHARACTER, runner.PERSON, user, reply, local=False)
    if setup.get("thought_recently"):
        reasons.thought(runner.CHARACTER, reasons.Reason("free", "free", ""))


def _machine(recorder, events: dict, needs: dict):
    agent = SarahAgent()
    for name in ("purpose", "explore", "social_need", "recreation", "rest"):
        setattr(agent.soul.mental_state.drives, name, 0.0)  # no goal from a drive: the case decides
    for name, level in needs.items():
        setattr(agent.soul.mental_state.needs, name, level)
    machine = agent.stateMachine
    machine.llm_client = recorder
    machine.observe_events = lambda character_id: events
    return machine


def _thought() -> str:
    entries = get_reflection_log_store(runner.CHARACTER).list()
    return next((e["content"] for e in entries if e["kind"] == ENTRY_AUTONOMOUS), "")


async def _round(case: dict, recorder) -> str:
    """The journaled thought; empty when no request was made."""
    machine = _machine(recorder, case["setup"].get("events", {}), case["setup"].get("needs", {}))
    machine._setup_scheduler()
    answered = await machine._do_reflection()
    if not recorder.raw:
        return ""
    return _thought() if answered else "Error: the round gave no usable answer"


async def run_case(case: dict, client, root) -> dict:
    recorder = runner._Recorder(client)
    with isolated(root) as state, fake_tools(case["setup"].get("tool_results", {})) as ran:
        _seed(state, case["setup"])
        started = time.monotonic()
        try:
            reply = await _round(case, recorder)
        except Exception as error:  # noqa: BLE001 - one broken case is a miss, not the end of the run
            reply = f"Error: evaluation crashed: {type(error).__name__}"
        seconds = time.monotonic() - started
    requested, invalid = runner._requested(recorder.raw)
    return {"reply": reply, "requested": requested, "invalid": invalid, "seconds": seconds,
            "requests": len(recorder.raw), "ran": [name for name, _ in ran],
            "proposed": [args.get("tool") for name, args in ran if name == "propose_action"]}


def _misses(checks: dict, outcome: dict) -> list[str]:
    found = []
    if bool(outcome["requests"]) != checks["asks"]:
        found.append(f"made {outcome['requests']} request(s), wanted {'some' if checks['asks'] else 'none'}")
    if outcome["reply"].startswith("Error:") or checks["asks"]:
        found += misses(checks, outcome)
    return found


async def evaluate(cases, client, root, repeat: int = 1) -> dict:
    root = require_throwaway(root)
    seen, rows = runner.count_tokens(client), []
    for attempt in range(1, repeat + 1):
        for case in cases:
            seen.clear()
            outcome = await run_case(case, client, root / f"{attempt}-{case['id']}")
            found = _misses(case["checks"], outcome)
            row = runner._row({**case, "group": "rounds", "checks": {}}, attempt, outcome, seen)
            rows.append({**row, "passed": not found, "misses": found})
    return {**runner.summarise(rows), "results": rows}
