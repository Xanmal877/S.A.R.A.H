"""An unattended round only with a reason, no repeated thoughts, in her own voice (#129)."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine
from modules import operator_stop, watchdog
from modules.context import assemble_autonomous_context
from modules.evals.voice import voice_misses
from modules.inbox import store as inbox
from modules.memory import conversation
from modules.reflection import ReflectionScheduler, reasons
from modules.soul.goals import controls, own_goals
from modules.soul.mental_state.mental_state import MentalState
from modules.soul.goals.goals import get_goal_store


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.store = get_goal_store("sarah")

    def home_goal(self):
        fields = own_goals.new_fields(own_goals.HOME_TEMPLATE, datetime.now(),
                                      {"kind": "home", "subject": "stargaze", "since": 0})
        fields["title"] = "(Simulated) Try to look at the stars in my home"
        return self.store.create_chosen(lambda goals: fields)


def final(text):
    return json.dumps({"final_answer": text})


class Rounds(Case):
    """The real state machine and scheduler; only the model's words are made up."""
    def machine(self, *replies):
        state = MentalState()
        for name in ("purpose", "explore", "social_need", "recreation", "rest"):
            setattr(state.drives, name, 0.0)
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent = SimpleNamespace(character_id="sarah", characterName="Sarah", currentTask="",
                                        soul=SimpleNamespace(mental_state=state))
        machine.llm_client = Mock(is_local=True)
        self.asked = AsyncMock(side_effect=[final(r) for r in replies] or None,
                               return_value=final("Nothing of note turned up here."))
        machine.llm_client.generate_decision = self.asked
        machine.screen_watcher = Mock(maybe_capture=AsyncMock())
        machine.screen_watcher.get_summary.return_value = None
        machine.hive_core = None
        machine.observation_module = Mock()
        machine.orchestrator_timeout_s = 5
        self.seen = {}
        machine.observe_events = lambda character_id: self.seen
        machine.find_reason = reasons.decide
        self.enterContext(patch("modules.context.assemble_autonomous_context", return_value="fixture"))
        self.clock, self.quiet = 0.0, None
        machine.reflection_scheduler = ReflectionScheduler(
            perception_fn=AsyncMock(), reflection_fn=machine._do_reflection,
            perception_interval_s=float("inf"), clock_fn=lambda: self.clock,
            quiet_fn=lambda: self.quiet)
        self.scheduler = machine.reflection_scheduler
        return machine

    async def ticks(self, machine, count=1):
        for _ in range(count):
            self.clock += 60
            await machine.StateMachineLogic()
            if self.scheduler._reflection_task:
                await asyncio.wait_for(asyncio.wait([self.scheduler._reflection_task]), 5)
        return self.asked.await_count

    def prompt(self):
        return self.asked.await_args.args[0]


class ReasonTests(Rounds):
    async def test_without_a_reason_there_is_one_free_thought_in_four_hours(self):
        machine = self.machine()
        self.assertEqual(await self.ticks(machine, 6), 1)
        status = self.scheduler.get_diagnostics()["reflection_status"]
        self.assertEqual(status, "nothing to think about")
        degraded, detail = watchdog.component_outcomes({"reflection_status": status})
        self.assertEqual((degraded, "reflection=nothing to think about" in detail), (False, True))

    async def test_the_december_30_ticks_cause_at_most_one_request(self):
        self.home_goal()
        machine = self.machine()
        machine.agent.soul.mental_state.needs.loneliness = 0.95
        self.assertLessEqual(await self.ticks(machine, 6), 1)

    async def test_a_new_event_is_a_reason_once(self):
        machine = self.machine()
        await self.ticks(machine)
        self.seen = {"service-failed": {"quill.service": {}}}
        self.assertEqual(await self.ticks(machine, 8), 4)  # her goal gets its three rounds, then none
        self.assertIn("the service quill.service has newly failed", self.asked.await_args_list[1].args[0])

    async def test_what_he_said_since_is_a_reason_once(self):
        machine = self.machine()
        await self.ticks(machine)
        conversation.record_turn("sarah", "local:operator", "My kettle leaks", "Noted.", local=True)
        self.assertEqual(await self.ticks(machine, 4), 2)
        self.assertIn("My kettle leaks", self.prompt())

    async def test_what_a_local_model_heard_is_not_quoted_to_a_cloud_one(self):
        machine = self.machine()
        machine.llm_client.is_local = False
        await self.ticks(machine)
        conversation.record_turn("sarah", "local:operator", "My kettle leaks", "Noted.", local=True)
        self.assertEqual(await self.ticks(machine), 2)
        self.assertNotIn("kettle", self.prompt())

    async def test_a_due_item_is_a_reason_once(self):
        machine = self.machine()
        await self.ticks(machine)
        yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()
        inbox.add("sarah", "local:operator", "Send the lease", source="operator", due=yesterday)
        self.assertEqual(await self.ticks(machine, 4), 2)
        self.assertIn("Send the lease", self.prompt())

    async def test_his_goal_is_a_reason_while_it_can_move(self):
        goal = self.store.create_goal("Sort the photos", status="active")
        machine = self.machine("Looked at the holiday album.", "The scans are dated wrongly.",
                               "Three folders are duplicates.")
        self.assertEqual(await self.ticks(machine, 2), 2)
        controls.apply("sarah", "pause", goal)
        self.assertEqual(await self.ticks(machine, 3), 2)


class VoiceTests(Rounds):
    async def test_the_prompt_names_its_reason_first_and_the_shape_of_an_answer(self):
        self.store.create_goal("Sort the photos", status="active")
        machine = self.machine()
        await self.ticks(machine)
        prompt = self.prompt()
        request = prompt[prompt.index("Why you are thinking now"):]
        self.assertIn("a goal can move, one he gave you: Sort the photos", request.splitlines()[0])
        for part in ("what you looked at", "what you found", "what follows", "two sentences at most",
                     "your simulated home once and do not explain"):
            self.assertIn(part, request)

    def test_machine_words_are_not_her_voice(self):
        said = "Since this is a purely cognitive simulation, my internal state is stable."
        self.assertEqual(len(voice_misses({"own_words": True}, said)), 4)
        self.assertEqual(voice_misses({"own_words": True}, "I watched the stars from the window."), [])


class HeldBackTests(Rounds):
    def setUp(self):
        super().setUp()
        self.store.create_goal("Sort the photos", status="active")

    async def test_quiet_time(self):
        machine = self.machine()
        self.quiet = "quiet hours"
        self.assertEqual(await self.ticks(machine, 3), 0)

    async def test_a_usage_limit(self):
        machine = self.machine()
        with patch("modules.usage.held", return_value="limit"):
            self.assertEqual(await self.ticks(machine, 3), 0)
        self.assertEqual(self.scheduler.get_diagnostics()["reflection_status"], "limit")

    async def test_the_operator_stop(self):
        machine = self.machine()
        operator_stop.stop("fixture")
        self.assertEqual(await self.ticks(machine, 3), 0)

    async def test_a_paused_goal_moves_nothing(self):
        machine = self.machine()
        await self.ticks(machine)
        controls.apply("sarah", "pause", self.store.list_goals()[0]["goal_id"])
        self.assertEqual(await self.ticks(machine, 3), 1)


class HomeGoalTests(Case):
    def test_a_round_is_not_given_the_home_goal_as_work(self):
        self.home_goal()
        agent = SimpleNamespace(character_id="sarah", currentTask="", soul=None)
        context = assemble_autonomous_context(agent, local_model=False)
        self.assertNotIn("look at the stars", context)


if __name__ == "__main__":
    unittest.main()
