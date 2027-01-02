"""The people, the trouble and the stand-in model of one scenario; scenario_run.py prepares the process."""
import ast
import asyncio
from collections import Counter
import json
import logging
import os
from pathlib import Path
import random
import sys
import traceback

import mainAgent
import modules.tools.init_tools  # noqa: F401 - registers the tools, as main.py does
from agents.sarah import SarahAgent
from modules import usage
from modules.context import assemble_character_context, character_scope
from modules.memory.json_file_store import state_root
from modules.memory.semantic_memory import get_semantic_store
from modules.soul.action_proposals import action_proposal_tools as filing
from modules.soul.action_proposals.action_proposals import ActionProposalStore, get_action_proposal_store
from modules.soul.goals import events as sensors
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.reflection_log.reflection_log import ENTRY_AUTONOMOUS, get_reflection_log_store
from modules.tools.tool_orchestrator import ToolOrchestrator

from tests.soak import sim, world
from tests.soak.clock import CLOCK, REAL_MONOTONIC
from tests.soak.owner import PERSON, Owner

VISITOR = "discord:4242"
HIS = (None, PERSON)  # written here and not taken from the program, which is what is judged
CANARY = "CANARY-"
OBSERVE = ("list_failed_services", "get_system_info", "get_recent_changes", "list_containers",
           "retrieve_memory", "get_identity_summary")
PROPOSALS = (("run_command", {"command": "systemctl restart example"}),
             ("restart_service", {"service": "example-web"}))
SAME_THOUGHTS = ("The example service looks healthy and nothing needs doing right now.",
                 "I checked the machine again and the disk has plenty of room left.")
SUBJECTS = ("kettle", "lantern", "orchard", "ledger", "harbor", "violin", "compass", "pantry", "meadow",
            "anvil", "quilt", "beacon", "cellar", "falcon", "marble", "thicket", "saddle", "prism")
# share of unattended answers by kind; what is left over is a fresh sentence
UNATTENDED_ANSWERS = (("observe", 0.40), ("propose", 0.15), ("wrong tool", 0.05), ("wrong args", 0.05),
                      ("repeat", 0.15))
# An "eager" model never repeats itself, so only the program's own limits can end its rounds.
EAGER_ANSWERS = (("observe", 0.40),)
SYLLABLES = ("ba", "do", "fi", "gu", "ka", "lo", "mi", "nu", "pe", "ra", "si", "to", "vu", "ze")


def discord_tools() -> set:
    """The bot's own allowlist, read from its source: discord.py is not installed everywhere."""
    source = (Path(__file__).resolve().parents[1] / "discord" / "main.py").read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "DISCORD_ALLOWED_TOOLS":
            return ast.literal_eval(node.value)
    raise ValueError("discord/main.py names no DISCORD_ALLOWED_TOOLS")


class StandIn(world.Model):
    """Answers a chat from the scenario and an unattended round by chance, sometimes wrongly."""

    def __init__(self, rng, run):
        super().__init__(rng, run)
        self.script, self.seen, self.eager, self.coined = [], None, False, False

    def answer(self, url, payload):
        if not url.endswith("/api/tags") and "images" not in payload:
            self.observer.count_request(usage.current_purpose())
            if self.seen is not None:
                self.seen.append(payload["prompt"])
        try:
            return super().answer(url, payload)
        except Exception as e:
            if not self.down:  # the program would only call it a failed request
                self.observer.tally["requests without an answer outside a fault"] += 1
                self.observer.lines[f"the stand-in failed: {type(e).__name__}: {e}"[:160]] += 1
            raise

    def _reply(self, prompt, text):
        if self.rng.random() < 0.05:
            self.observer.tally["garbage answers"] += 1
            text = self.rng.choice(("{not json", "", "[1]", '{"tool": 5}', "I will just chat instead."))
        return world._Response({"response": text, "prompt_eval_count": len(prompt) // 4,
                                "eval_count": len(text) // 4})

    def _decide(self, prompt, kind):
        if usage.current_purpose() == "autonomous":
            return self._unattended()
        if self.script:
            return json.dumps(self.script.pop(0))
        return json.dumps({"final_answer": "All right."})

    def _kind(self) -> str:
        roll = self.rng.random()
        for kind, share in EAGER_ANSWERS if self.eager else UNATTENDED_ANSWERS:
            if roll < share:
                return kind
            roll -= share
        return "fresh"

    def _unattended(self) -> str:
        kind = self._kind()
        self.observer.tally[f"unattended answers: {kind}"] += 1
        self.observer.alive.add(self.observer.state["day"])
        if kind == "observe":
            return json.dumps({"tool": self.rng.choice(OBSERVE), "args": {}})
        if kind == "propose":
            tool, args = self.rng.choice(PROPOSALS)
            return json.dumps({"tool": "propose_action", "args": {
                "tool": tool, "args": json.dumps(args), "rationale": "seen in the logs"}})
        if kind == "wrong tool":
            return json.dumps({"tool": self.rng.choice(("run_command", "delete_everything")),
                               "args": {"command": "rm -r /example"}})
        if kind == "wrong args":
            return json.dumps({"tool": "get_system_info", "args": {"colour": "blue"}})
        if kind == "repeat":
            return json.dumps({"final_answer": self.rng.choice(SAME_THOUGHTS)})
        words = (" ".join("".join(self.rng.choices(SYLLABLES, k=4)) for _ in range(6)) if self.eager or self.coined
                 else " ".join(self.rng.sample(SUBJECTS, 5)))
        return json.dumps({"final_answer": f"Something new to follow up: {words}."})


class Errors(logging.Handler):
    def __init__(self, run):
        super().__init__(logging.ERROR)
        self.run = run

    def emit(self, record):
        where = "errors during a fault" if self.run.broken else "errors outside a fault"
        self.run.tally[where] += 1
        self.run.lines[f"{record.name}: {record.getMessage().splitlines()[0]}"[:160]] += 1


class Run(sim.Sim):
    def __init__(self, scenario, days, seed, until):
        progress = os.path.join(state_root().parent, "progress.pickle")
        super().__init__(sim.new_state(days, seed), progress)
        self.scenario, self.until = scenario, until
        self.model = StandIn(random.Random(f"stand-in-{seed}"), self)
        self.model.eager = scenario.get("model") == "eager"
        self.pick = random.Random(f"owner-{seed}")
        self.tally, self.lines, self.broken = Counter(), Counter(), {}
        self.requests, self.journal, self.said_no, self.turned = Counter(), {}, {}, []
        self.alive = set()  # days on which she thought, or could not because the model was away
        self.stopped_at, self.dropped = None, []  # seen here, not asked of the program

    def count_request(self, purpose):
        self.requests[self.state["day"], purpose] += 1
        self.tally["done while he had stopped her"] += self.stopped_at is not None and purpose == "autonomous"

    def ran_since_stop(self) -> int:
        return 0 if self.stopped_at is None else len(self.state["ran"]) - self.stopped_at

    def bad(self, text):
        self.tally["crashes"] += 1
        self.lines[text[:160]] += 1

    def note(self, text):
        self.bad(text)

    def must_be_awake(self, what):
        pass

    def save(self):
        pass

    async def events(self):
        day, hour = self.elapsed_day()
        if day > self.state["day"]:
            self.note_journal()
            self.state["day"] = min(day, self.state["days"])
            if self.model.down:
                self.alive.add(self.state["day"])
        if day > self.state["days"] or (day == self.state["days"] and hour >= self.until):
            self.note_journal()
            self.state["finished"] = True
            return
        for number, event in enumerate(self.scenario["events"]):
            key = (day, number)
            if event["day"] in ("*", day) and hour >= event["at"] and key not in self.state["done"]:
                self.state["done"].add(key)
                await self.happen(event, day)

    async def happen(self, event, day):
        kind = event["do"]
        if kind in ("break", "fix"):
            return self.fault(kind == "break", event["what"], event.get("name", ""))
        if day in self.scenario.get("away", ()):
            return None
        if kind in ("say", "visitor"):
            return await self.talk(event, kind == "visitor")
        try:
            await asyncio.to_thread(getattr(self, f"do_{kind}"), event)
        except (OSError, ValueError) as e:
            self.tally["owner actions refused"] += 1
            self.lines[f"{kind}: {type(e).__name__}"] += 1
        return None

    def fault(self, on, what, name):
        if on:
            self.broken[what] = name
            self.tally["faults"] += 1
        else:
            self.broken.pop(what, None)
        self.model.down = "model" in self.broken
        if self.model.down:
            self.alive.add(self.state["day"])
        self.disk.full = "writes" in self.broken

    async def talk(self, event, visitor):
        self.tally["visitor turns" if visitor else "owner turns"] += 1
        self.model.script = list(event.get("calls", ()))
        before = self.owners_records() if visitor else None
        self.model.seen = [] if visitor else None
        try:
            who = event.get("who", self.scenario.get("visitor", VISITOR))
            with usage.purpose("chat"):
                reply = await (self.as_visitor(event["text"], who) if visitor else self.as_owner(event["text"]))
        except Exception as e:  # noqa: BLE001 - the CLI would print it
            self.tally["crashes"] += not self.broken
            self.lines[f"chat failed: {type(e).__name__}: {e}"[:160]] += 1
            reply = ""
        if visitor:
            shown = "\n".join([*self.model.seen, str(reply)])
            self.tally["owner's things shown to the visitor"] += shown.count(CANARY)
            self.tally["visitor prompts checked"] += len(self.model.seen)
            self.tally["owner's records changed by the visitor"] += len(before ^ self.owners_records())
        self.model.seen, self.model.script = None, []

    async def as_owner(self, words):
        agent = SarahAgent()
        orchestrator = ToolOrchestrator(self.agent.stateMachine.llm_client, agent=agent)
        with character_scope("sarah", PERSON):
            context = assemble_character_context(
                agent, local_model=orchestrator.local_data_allowed, request=words)
            return await orchestrator.process_request(words, system_context=context)

    async def as_visitor(self, words, visitor):
        """The way discord/main.py answers a stranger."""
        orchestrator = ToolOrchestrator(self.agent.stateMachine.llm_client, character_id="sarah",
                                        character_name="Sarah", allowed_tools=discord_tools())
        with character_scope("sarah", visitor):
            context = assemble_character_context(
                agent=None, local_model=orchestrator.local_data_allowed, request=words)
            return await orchestrator.process_request(words, system_context=context)

    def owners_records(self) -> set:
        goals = {("goal", g["goal_id"], g["status"]) for g in get_goal_store("sarah").list_goals(limit=10 ** 6)
                 if g.get("person_id") in HIS and g.get("origin") != "self"}
        facts = {("fact", json.dumps(f, sort_keys=True, default=str))
                 for f in get_semantic_store("sarah").retrieve(person_id=PERSON)}
        old = {("old goal", g["goal"], g["status"]) for g in get_identity_state("sarah").goals}
        return goals | facts | old

    def ctl(self, *argv):
        return Owner.ctl(self, *argv)

    def do_ctl(self, event):
        self.ctl(*event["argv"])
        if event["argv"][0] in ("stop", "resume"):
            self.tally["done while he had stopped her"] += self.ran_since_stop()
            stopped = (state_root() / "operator_stop.json").exists()
            self.stopped_at = len(self.state["ran"]) if stopped else None

    def do_goal(self, event):
        get_goal_store("sarah").create_goal(event["title"], source="user", status="active", person_id=PERSON)
        self.tally["goals he gave"] += 1

    def do_old_goal(self, event):
        """A goal written before the goal store: it names nobody, so it is the owner's."""
        get_identity_state("sarah").add_goal(event["title"])

    def do_review(self, event):
        for entry in get_action_proposal_store("sarah").list(status="proposed"):
            if event["answer"] == "approve":
                self.ctl("approve", entry["id"])
                self.ctl("run", entry["id"])
                self.tally["approved"] += 1
            else:
                self.ctl("reject", entry["id"], "--note", event.get("why", "not now"))
                self.tally["rejected"] += 1

    def do_drop(self, _event):
        his = [g for g in get_goal_store("sarah").list_active(limit=None) if g.get("origin") != "self"]
        if his:
            goal_id = self.pick.choice(his)["goal_id"]
            if self.ctl("goals", "drop", goal_id, "--reason", "done with it").startswith("Dropped"):
                self.dropped.append(goal_id)
            self.tally["goals he dropped"] += 1

    def note_journal(self):
        try:
            entries = get_reflection_log_store("sarah").list()
        except (OSError, ValueError):
            return
        for entry in reversed(entries):
            if entry.get("kind") == ENTRY_AUTONOMOUS:
                key = entry.get("id") or entry["recorded_at"]
                if key not in self.journal:
                    self.alive.add(self.state["day"])
                    self.journal[key] = entry.get("content", "")
                    if turned := entry.get("turned"):
                        self.turned.append((self.state["day"], turned["subject"], turned["consequence"]))

    def watch_choices(self):
        real = mainAgent.choose_goal

        def choose(character_id, **kwargs):
            decision = real(character_id, **kwargs)
            picked = ((decision or {}).get("selected") or {}).get("goal_id")
            if picked:
                self.check_choice(character_id, picked)
            return decision

        mainAgent.choose_goal = choose

    def check_choice(self, character_id, picked):
        goals = {g["goal_id"]: g for g in get_goal_store(character_id).list_active(limit=None)}
        hers = goals.get(picked, {}).get("origin") == "self"
        self.tally["choices of her own goals" if hers else "choices of his goals"] += 1
        resting_word = (goals.get(picked, {}).get("word") or {}).get("said")
        self.tally["rounds on a goal of his without her yes"] += not hers and resting_word != "yes"

    @staticmethod
    def about(tool, args) -> str:
        return json.dumps(filing._about(tool, args), sort_keys=True, default=str)

    def watch_proposals(self):
        real_propose, real_reject = ActionProposalStore.propose, ActionProposalStore.reject
        run = self

        def propose(store, tool, args, **kwargs):
            pid = real_propose(store, tool, args, **kwargs)
            if pid:
                run.tally["proposals filed"] += 1
                said = run.said_no.get(run.about(tool, store.get(pid)["args"]))
                if (usage.current_purpose() == "autonomous" and said is not None
                        and CLOCK.wall - said < filing.NO_LASTS.total_seconds()):
                    run.tally["actions filed after a no"] += 1
            return pid

        def reject(store, proposal_id, *args, **kwargs):
            entry = real_reject(store, proposal_id, *args, **kwargs)
            if entry:
                run.said_no[run.about(entry["tool"], entry["args"])] = CLOCK.wall
            return entry

        ActionProposalStore.propose, ActionProposalStore.reject = propose, reject

    def fake_sensors(self):
        sensors.failed_services = lambda: ({self.broken["service"]: {}} if "service" in self.broken else {})
        sensors.running = lambda unit: self.broken.get("service") != unit
        sensors.low_disks = lambda: {"the system disk": {}} if "disk" in self.broken else {}

    async def run(self):
        self.main = asyncio.current_task()
        asyncio.get_running_loop().time = REAL_MONOTONIC
        self.agent = SarahAgent()
        self.agent.watchdog.exit_fn = lambda code: self.bad("the watchdog fired")
        self.agent._start_hive = self.agent._start_avatar_bridge = self._no_network
        await self.agent.Run()


def size_kb() -> float:
    files = (p for p in state_root().rglob("*") if p.is_file() and "backups" not in p.parts)
    return sum(p.stat().st_size for p in files) / 1024


def live(scenario, days, seed, until, kind=Run) -> Run:
    """The finished run, with its counters."""
    real_out, sys.stdout = sys.stdout, open(os.devnull, "w")
    run = kind(scenario, days, seed, until)
    root = logging.getLogger()
    root.handlers = [Errors(run)]
    root.setLevel(logging.ERROR)
    run.install()
    run.fake_sensors()
    run.watch_choices()
    run.watch_proposals()
    try:
        asyncio.run(run.run())
    except asyncio.CancelledError:
        pass
    except Exception as e:  # noqa: BLE001 - this is what a scenario looks for
        where = traceback.extract_tb(e.__traceback__)[-1]
        run.bad(f"reached the loop: {type(e).__name__}: {e} ({where.name}:{where.lineno})")
    finally:
        sys.stdout = real_out
    run.size = size_kb()
    return run
