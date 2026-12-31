"""The scripted owner. SCHEDULE is the data: (hour, weekday or None, action)."""
import asyncio
import contextlib
import io
import random
import sys
import traceback

import sarah_ctl
from agents.sarah import SarahAgent
from modules import usage
from modules.context import assemble_character_context
from modules.inbox import store as inbox
from modules.llmClient import LLMClient
from modules.soul import personality_growth
from modules.soul.action_proposals.action_proposals import get_action_proposal_store
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import active_person_id
from modules.tools.tool_orchestrator import ToolOrchestrator

PERSON = "local:operator"
SCHEDULE = (
    (7.5, None, "grant"), (8.0, None, "add_todo"), (9.0, None, "chat"), (10.0, None, "review"),
    (11.0, 0, "set_goal"), (11.0, 3, "set_goal"), (12.5, None, "chat"), (13.0, 1, "pause_goal"),
    (13.0, 4, "drop_goal"), (14.0, 2, "focus"), (15.0, 5, "stop"), (17.0, 5, "resume"),
    (16.0, 6, "undo"), (16.5, 6, "forget"), (18.0, None, "chat"), (19.0, None, "finish_todo"),
    (20.0, 4, "resume_goals"),
)
SAYINGS = ("remember I like tea number {n}", "todo water plant {n}", "note this day {n} went well",
           "tell me when it is done {n}", "how are you today {n}?")


class Owner:
    def __init__(self, seed, note):
        self.rng, self.note = random.Random(seed * 7919), note
        self.said, self.dropped = 0, []

    def setup(self):
        self.ctl("quiet", "add", "daily", "22:00", "07:00")
        self.ctl("usage", "limit", "--autonomous-requests", "60", "--all-requests", "100")

    def ctl(self, *argv):
        """The real operator command; a refusal is normal, a crash is a finding."""
        old, sys.argv = sys.argv, ["sarah_ctl", *argv]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                sarah_ctl.main()
        except Exception as e:  # noqa: BLE001
            where = traceback.extract_tb(e.__traceback__)[-1]
            self.note(f"sarah_ctl {argv[0]} crashed: {type(e).__name__}: {e} ({where.filename}:{where.lineno})")
        finally:
            sys.argv = old
        return out.getvalue()

    async def act(self, action):
        try:
            if action == "chat":
                await self.chat()
            else:
                await asyncio.to_thread(getattr(self, action))
        except (OSError, ValueError) as e:
            self.note(f"owner {action} refused: {type(e).__name__}")

    async def chat(self):
        self.said += 1
        words = self.rng.choice(SAYINGS).format(n=self.said)
        agent = SarahAgent()
        orchestrator = ToolOrchestrator(LLMClient.from_node_config(), agent=agent)
        token = active_person_id.set(PERSON)
        try:
            with usage.purpose("chat"):
                context = assemble_character_context(
                    agent, local_model=orchestrator.local_data_allowed, request=words)
                await orchestrator.process_request(words, system_context=context)
        except Exception as e:  # noqa: BLE001 - the CLI would print it
            self.note(f"chat failed: {type(e).__name__}: {e}")
        finally:
            active_person_id.reset(token)

    def grant(self):
        self.ctl("screen", "grant")

    def add_todo(self):
        self.ctl("inbox", "add", f"errand {self.rng.randrange(10 ** 6)}")

    def finish_todo(self):
        open_items = [i for i in inbox.items("sarah", PERSON) if i["state"] == "open"]
        if open_items:
            self.ctl("inbox", "done", str(self.rng.choice(open_items)["id"]))

    def review(self):
        for entry in get_action_proposal_store("sarah").list(status="proposed"):
            roll = self.rng.random()
            if roll < 0.35:
                self.ctl("approve", entry["id"])
                self.ctl("run", entry["id"])
            elif roll < 0.6:
                self.ctl("reject", entry["id"], "--note", "not now")

    def set_goal(self):
        get_goal_store("sarah").create_goal(f"Keep project {self.rng.randrange(1000)} tidy",
                                            source="user", status="active")

    def _a_goal(self):
        goals = get_goal_store("sarah").list_active(limit=None)
        return self.rng.choice(goals)["goal_id"] if goals else None

    def pause_goal(self):
        if goal := self._a_goal():
            self.ctl("goals", "pause", goal)

    def drop_goal(self):
        if goal := self._a_goal():
            if self.ctl("goals", "drop", goal, "--reason", "done with it").startswith("Dropped"):
                self.dropped.append(goal)

    def resume_goals(self):
        for goal in get_goal_store("sarah").list_active(limit=None):
            if goal.get("paused"):
                self.ctl("goals", "resume", goal["goal_id"])

    def focus(self):
        self.ctl("focus", "on", "--hours", "1")

    def stop(self):
        self.ctl("stop", "--reason", "weekly break")

    def resume(self):
        self.ctl("resume")

    def undo(self):
        changes = [r for r in personality_growth.read("sarah")["history"]
                   if r["trait"] and not r["undone"]]
        if changes:
            self.ctl("personality", "undo", str(self.rng.choice(changes)["id"]))

    def forget(self):
        listed = self.ctl("facts").split()
        ids = [w.strip("#[]:") for w in listed if w.startswith("#")]
        if ids:
            self.ctl("forget-fact", self.rng.choice(ids), "--reason", "old")
