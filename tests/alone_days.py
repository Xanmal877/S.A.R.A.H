"""Fourteen days of her alone, on a simulated clock, with a model client that raises on any use.

Run as a program (the clock goes in before the application is imported): alone_days.py SEED [DAYS].
Prints one JSON object. The tools are fakes; the state root must be SARAH_STATE_DIR."""
import asyncio
import contextlib
import functools
import json
import os
import random
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.soak import clock  # noqa: E402

clock.install()

from datetime import datetime  # noqa: E402

from mainAgent import SarahStateMachine  # noqa: E402
from modules.reflection import ReflectionScheduler, reasons  # noqa: E402
from modules.mind import alone  # noqa: E402
from modules.soul.action_proposals import get_action_proposal_store  # noqa: E402
from modules.soul.goals.goals import get_goal_store  # noqa: E402
from modules.soul.mental_state.mental_state import MentalState  # noqa: E402
from modules.soul.reflection_log.reflection_log import get_reflection_log_store  # noqa: E402
from modules.tools.init_tools import register_all_tools  # noqa: E402
from modules.tools.tool_registry import registry  # noqa: E402

GOALS = ("Sort my spreadsheet of expenses", "Keep an eye on the disk space", "Check that no service is failing")
STEP = int(os.environ.get("ALONE_STEP", 1800))


class NoModel:
    calls = []
    is_local = False

    def __getattr__(self, name):
        self.calls.append(name)
        raise AssertionError(f"a model client was used: {name}")


def fake(name, func):
    info = registry.get_tool(name)
    info["func"] = functools.wraps(info["func"])(func)


def machine(world):
    made = SarahStateMachine.__new__(SarahStateMachine)
    made.agent = SimpleNamespace(character_id="sarah", characterName="Sarah", currentTask="",
                                 soul=SimpleNamespace(mental_state=MentalState()))
    made.llm_client = NoModel()
    made.find_reason = reasons.decide
    made.observe_events = lambda character: {"service-failed": {name: {} for name in world["failed"]},
                                             "disk-low": {"the system disk": {}} if world["disk"] > 92 else {}}
    made.screen_watcher = made.hive_core = None
    made.orchestrator_timeout_s = 30
    made.reflection_scheduler = ReflectionScheduler(perception_fn=None, reflection_fn=None)
    return made


def tools(world):
    fake("list_failed_services", lambda: "\n".join(f"{n} loaded failed failed" for n in world["failed"])
         or "0 loaded units listed.")
    fake("service_status", lambda service: f"Active: {'failed' if service in world['failed'] else 'active'}")
    fake("get_system_info", lambda: {"disks": {"/": {"percent": world["disk"]}}, "memory": {"percent": 30}})
    fake("get_recent_changes", lambda: json.dumps(world["changes"]))
    fake("list_containers", lambda all=True: "CONTAINER ID  STATUS  NAMES\nab  Up 2 days  quill")
    fake("retrieve_memory", lambda key: "No memory found")
    fake("get_identity_summary", lambda: "interests: maps")
    fake("media_status", lambda: "No media players")
    fake("list_media_players", lambda: "No media players")


def happen(world, rng, day, thoughts):
    """What changes on the machine over a day."""
    world["disk"] = rng.choice((40, 41, 85, 95))
    world["failed"] = ["quill.service"] if day % 5 in (1, 2) else []
    if rng.random() < 0.4:
        world["changes"] = [*world["changes"], {"action": f"change {day}"}]


async def live(seed, days):
    rng, world = random.Random(seed), {"failed": [], "disk": 40, "changes": []}
    register_all_tools()
    tools(world)
    clock.CLOCK.wall = datetime(2027, 3, 1, 6, 0).timestamp()
    made, store = machine(world), get_goal_store("sarah")
    real, last = alone.round, {}

    async def noted(agent, want, hands):
        last["want"], last["thought"] = want, await real(agent, want, hands)
        return last["thought"]
    alone.round = noted
    his = [store.create_goal(title, status="active") for title in GOALS]
    thoughts, seen, errors, outcomes = [], set(), 0, {}
    for tick in range(days * 86400 // STEP):
        if tick % (86400 // STEP) == 0:
            happen(world, rng, tick * STEP // 86400, thoughts)
        clock.CLOCK.advance(STEP)
        made.agent.soul.mental_state.tick(0.1 * STEP)
        result = await made._do_reflection()
        outcomes[str(result)] = outcomes.get(str(result), 0) + 1
        errors += result is False
        for entry in get_reflection_log_store("sarah").list()[::-1]:
            if entry["id"] not in seen and entry["kind"] == "autonomous":
                seen.add(entry["id"])
                thought, reason = last["thought"], last["want"].reason
                thoughts.append({"day": tick * STEP // 86400 + 1, "kind": reason.kind if reason else "",
                                 "about": thought.about, "did": list(thought.did), "found": thought.found,
                                 "line": entry["content"]})
    proposals = get_action_proposal_store("sarah").list(limit=10 ** 6)
    goals = {g["title"]: g for g in store.list_goals() if g["goal_id"] in his}
    return {"model_calls": NoModel.calls, "errors": errors, "outcomes": outcomes, "thoughts": thoughts,
            "rounds": reasons.tally("sarah", datetime(2027, 3, 1).date(), datetime.now().date()),
            "goals": {t: g.get("checkpoint") for t, g in goals.items()},
            "proposals": [[p["tool"], p["args"], p["status"], p["created_at"]] for p in proposals]}


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):  # she prints her thoughts as she goes
        report = asyncio.run(live(int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 14))
    print(json.dumps(report))
