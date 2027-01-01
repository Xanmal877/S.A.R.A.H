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
from modules import digest, operator_stop, watchdog
from modules.context import assemble_autonomous_context, character_scope
from modules.evals.voice import voice_misses
from modules.inbox import store as inbox
from modules.memory import conversation
from modules.reflection import ReflectionScheduler
from modules.soul.goals import controls, own_goals, step_edits
from modules.soul.goals.commitment import choose_goal, read_state
from modules.soul.mental_state.mental_state import MentalState
from modules.soul.reflection_log.reflection_log import get_reflection_log_store
from modules.tools.executor import executor
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry

try:
    from modules.evals import rounds as eval_rounds
    from modules.reflection import reasons
except ImportError:  # the old code: the behaviour tests below still run and fail there
    eval_rounds = reasons = None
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
        machine.find_reason = getattr(reasons, "decide", None)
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
        machine = self.machine("Quiet evening.", "The unit quill stopped at noon.",
                               "Its config names a missing folder.", "Nobody restarted it yet.")
        await self.ticks(machine)
        self.seen = {"service-failed": {"quill.service": {}}}
        self.assertEqual(await self.ticks(machine, 8), 4)  # her goal gets its three rounds, then none
        self.assertIn("the service quill.service has newly failed", self.asked.await_args_list[1].args[0])

    async def test_what_he_said_since_is_a_reason_once(self):
        machine = self.machine()
        await self.ticks(machine)
        conversation.record_turn("sarah", "local:operator", "My kettle leaks", "Noted.", local=True)
        self.assertEqual(await self.ticks(machine, 4), 2)
        self.assertIn('he said to you: "My kettle leaks" and you answered: "Noted."', self.prompt())
        self.assertIn("settled: do not answer it again", self.prompt())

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
        step_edits.apply("sarah", "add", goal, text="look at it")  # without one a second look waits (#184)
        machine = self.machine("Looked at the holiday album.", "The scans are dated wrongly.",
                               "Three folders are duplicates.")
        self.assertEqual(await self.ticks(machine, 2), 2)
        controls.apply("sarah", "pause", goal)
        self.assertEqual(await self.ticks(machine, 3), 2)


# Two thoughts from the December 30 live run that say the same.
STARGAZING = ("I'm currently immersed in my inner world, standing by the window and observing the stars.",
              "I'm still standing by the window in my inner world, observing the stars.")


class RepeatTests(Rounds):
    def journal(self):
        return [e["content"] for e in get_reflection_log_store("sarah").list()]

    async def test_a_thought_said_before_is_counted_and_its_reason_rests(self):
        step_edits.apply("sarah", "add", self.store.create_goal("Watch the sky", status="active"), text="look up")
        machine = self.machine(*STARGAZING, "The invoices folder has two copies of March.")
        self.assertEqual(await self.ticks(machine, 2), 2)
        self.assertEqual(self.journal(), [STARGAZING[0]])
        self.assertEqual(await self.ticks(machine, 5), 2)  # the goal rests, the free thought is not due
        today = datetime.now().date()
        self.assertEqual(reasons.tally("sarah", today, today), {"goal": 2, "repeated": 1, "saved": 5})

    async def test_the_rest_ends_after_six_hours(self):
        self.store.create_goal("Watch the sky", status="active")
        machine = self.machine(*STARGAZING)
        await self.ticks(machine, 3)
        later = datetime.now() + timedelta(hours=6, minutes=1)
        decision = {"selected": {"goal_id": self.store.list_goals()[0]["goal_id"], "title": "x"}}
        self.assertEqual(reasons.decide("sarah", decision, True, later).kind, "goal")

    async def test_different_findings_are_both_journaled(self):
        step_edits.apply("sarah", "add", self.store.create_goal("Check services", status="active"), text="look")
        machine = self.machine("The web service failed; restart it.", "The db service failed; restart it.")
        await self.ticks(machine, 2)
        self.assertEqual(len(self.journal()), 2)

    async def test_the_digest_shows_reasons_and_saved_requests(self):
        machine = self.machine()
        await self.ticks(machine, 4)
        self.assertIn("rounds by reason: 1 free; 3 request(s) saved with nothing to think about; "
                      "0 repeated thought(s) not journaled", digest.build("sarah", lambda _: []))


class HisGoalTests(Rounds):
    """Live on December 30: a goal given in chat belongs to him, and no round ever worked on it."""
    async def given(self, person, title="Check that the clock is right"):
        register_all_tools()
        with character_scope("sarah", person):
            await executor.execute("create_goal", title=title)
        return next(g["goal_id"] for g in self.store.list_active(limit=None) if g["title"] == title)

    async def test_a_goal_he_gave_in_chat_is_worked_on(self):
        gid = await self.given("local:operator")
        step_edits.apply("sarah", "add", gid, text="look at it")
        await self.ticks(self.machine())
        self.assertIn("a goal can move, one he gave you: Check that the clock", self.prompt())
        self.assertEqual(self.store.get_goal(gid)["steps"][0]["state"], "doing")

    async def test_she_is_told_that_a_new_goal_needs_no_activation(self):
        register_all_tools()
        with character_scope("sarah", "local:operator"):
            said = await executor.execute("create_goal", title="Check the clock")
        self.assertIn("needs no activation", said)
        self.assertEqual(choose_goal("sarah")["selected"]["title"], "Check the clock")

    async def test_he_can_focus_it_and_it_comes_before_hers(self):
        hers = self.store.create_goal("Study the moon", status="active", priority=5, origin="self")
        gid = await self.given("local:operator")
        self.assertEqual(choose_goal("sarah")["selected"]["goal_id"], hers)
        controls.apply("sarah", "focus", gid)
        self.assertEqual(choose_goal("sarah")["selected"]["goal_id"], gid)

    async def test_one_goal_alone_rests_after_six_rounds_unless_it_moves(self):
        words = "amber birch cobalt dune ember fjord grove heron iris jade kelp lotus maple nectar onyx pine".split()
        replies = [" ".join(word + str(i) for word in words[i % 8:i % 8 + 6]) for i in range(60)]
        for focused in (False, True):
            with self.subTest(focused=focused):
                gid = await self.given("local:operator", f"Watch the sky {focused}")
                if focused:
                    controls.apply("sarah", "focus", gid)
                machine = self.machine(*replies[30 * focused:])
                first = await self.ticks(machine, 20)
                self.assertLessEqual(first, 7)  # one of them is a free thought or what he did
                step_edits.apply("sarah", "add", gid, text="look at it")
                self.assertGreater(await self.ticks(machine, 3), first + 1)
                controls.apply("sarah", "drop", gid, "done")

    async def test_a_step_that_passes_keeps_it_awake(self):
        with character_scope("sarah", "local:operator"):
            gid = self.store.create_goal("Many steps", status="active")
        for passed in (False, True, *[False] * 5):
            reasons.thought("sarah", reasons.Reason("goal", gid, ""), goal_id=gid, moved=passed)
            self.assertNotIn(gid, read_state("sarah")["resting"])
        reasons.thought("sarah", reasons.Reason("goal", gid, ""), goal_id=gid)
        self.assertIn(gid, read_state("sarah")["resting"])

    async def test_somebody_elses_goal_stays_out(self):
        await self.given("discord:7", "Buy the secret present")
        machine = self.machine()
        await self.ticks(machine)
        self.assertNotIn("secret present", self.prompt())
        with character_scope("sarah", None):
            self.assertNotIn("secret present", assemble_autonomous_context(None, local_model=True))

    async def test_a_person_on_discord_does_not_see_his(self):
        await self.given("local:operator")
        with character_scope("sarah", "discord:7"):
            self.assertNotIn("clock", await executor.execute("list_active_goals"))


class StepTests(Rounds):
    """Where steps (#130) and reasons meet."""
    def goal(self, *checks, title="Move the archive"):
        gid = self.store.create_goal(title, status="active")
        for number, check in enumerate(checks, 1):
            step_edits.apply("sarah", "add", gid, text=f"step {number}", check=check)
        return gid

    def state(self, gid, number=1):
        return self.store.get_goal(gid)["steps"][number - 1]["state"]

    async def test_a_step_is_not_in_progress_without_a_round(self):
        gid = self.goal(None)
        machine = self.machine()
        machine.find_reason = lambda *args: None
        self.assertEqual((await self.ticks(machine, 2), self.state(gid)), (0, "open"))
        machine.find_reason = reasons.decide
        await self.ticks(machine)
        self.assertEqual(self.state(gid), "doing")

    async def test_a_passed_step_is_not_rested_for_similar_words(self):
        register_all_tools()
        check = {"tool": "list_failed_services", "want": "contains", "value": "none"}
        gid = self.goal(check, check)
        with patch.dict(registry.get_tool("list_failed_services"), {"func": lambda: "none"}):
            await self.ticks(self.machine(*STARGAZING), 2)
        self.assertEqual([self.state(gid, 1), self.state(gid, 2)], ["done", "done"])
        self.assertNotIn(gid, read_state("sarah")["resting"])

    async def test_a_goal_that_waits_for_him_leaves_the_turn_to_the_next(self):
        waiting, other = self.goal(None, title="First"), self.goal(title="Second")
        step_edits.apply("sarah", "tick", waiting, number=1)
        machine = self.machine()
        await self.ticks(machine)
        self.assertIn("a goal can move, one he gave you: Second", self.prompt())
        controls.apply("sarah", "pause", other)
        self.assertEqual(await self.ticks(machine, 3), 1)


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


class ScriptedModel:
    """Stands in for a model in the evaluation: reads a service first, then answers."""
    is_local = False

    async def generate_decision(self, prompt):
        if "quillsync" in prompt and "\nTOOL: " not in prompt:
            return json.dumps({"tool": "service_status", "args": {"service": "quillsync"}})
        if "quillsync" in prompt:
            return final("I read quillsync: its config file is missing. Restoring that file comes next.")
        return final("I looked at your list: the signed lease is overdue.")


class EvaluationTests(Case):
    async def test_the_four_cases_run_through_the_real_round(self):
        with tempfile.TemporaryDirectory() as root:
            found = await eval_rounds.evaluate(eval_rounds.load(), ScriptedModel(), root)
        self.assertEqual({row["id"]: row["misses"] for row in found["results"]},
                         {case["id"]: [] for case in eval_rounds.load()})
        self.assertEqual(found["total"], len(eval_rounds.load()))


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
