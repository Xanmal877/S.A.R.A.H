"""Goals of her own (#94): created from drives, finished or given up by the runtime."""
import asyncio
import inspect
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine
from modules import operator_stop
from modules.soul.goals import get_goal_store
from modules.soul.mental_state.mental_state import MentalState

try:
    from modules.memory import goal_tools
    from modules.soul.goals import own_goals, rounds
except ImportError:  # the old code: the behaviour tests below still run and fail there
    own_goals = rounds = None

NOW = datetime(2027, 1, 4, 9, 0)
EAGER = {"purpose": 0.75, "explore": 0.6, "social_need": 0.9, "recreation": 0.9, "rest": 0.4}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.store = get_goal_store("sarah")

    def mine(self):
        return [g for g in self.store.list_goals() if g.get("origin") == "self"]

    def machine(self, *replies):
        state = MentalState()
        state.drives.purpose = state.drives.social_need = state.drives.recreation = 1.0
        state.needs.boredom = 0.9
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent = SimpleNamespace(character_id="sarah", characterName="Sarah",
                                        soul=SimpleNamespace(mental_state=state), currentTask="")
        machine.llm_client = Mock(is_local=True)
        machine.llm_client.generate_decision = self.decide = AsyncMock(side_effect=replies)
        machine.screen_watcher = Mock()
        machine.screen_watcher.get_summary.return_value = None
        machine.hive_core = None
        machine.observation_module = Mock()
        machine.orchestrator_timeout_s = 5
        machine.reflection_scheduler = None
        self.enterContext(patch("modules.context.assemble_autonomous_context",
                                return_value="fixture"))
        return machine, state


def final(text):
    return json.dumps({"final_answer": text})


def use(tool):
    return json.dumps({"tool": tool, "args": {}})


class OldBehaviourTests(Case):
    async def test_an_idle_round_with_strong_drives_makes_a_goal_of_her_own(self):
        machine, _ = self.machine(final("noted"))
        self.assertTrue(await machine._do_reflection())
        self.assertEqual(len(self.store.list_goals()), 1)

    async def test_four_rounds_on_one_goal_do_not_ask_the_same_question(self):
        self.store.create_goal("Sort the photos", status="active")
        machine, _ = self.machine(*[final(f"answer {n}") for n in range(4)])
        for _ in range(4):
            await machine._do_reflection()
        prompts = [call.args[0] for call in self.decide.await_args_list]
        self.assertEqual(len(set(prompts)), 4)


class CreationTests(Case):
    def test_record_is_general_lowest_priority_and_fixed_text(self):
        gid = own_goals.consider("sarah", EAGER, NOW)
        goal = self.store.get_goal(gid)
        template = next(t for t in own_goals.TEMPLATES if t["id"] == goal["template"])
        self.assertEqual((goal["origin"], goal["status"], goal["priority"], goal["person_id"]),
                         ("self", "proposed", 1, None))
        self.assertEqual((goal["title"], goal["desired_outcome"]),
                         (template["title"], template["desired_outcome"]))

    def test_strongest_drive_wins_and_ties_go_by_id(self):
        gid = own_goals.consider("sarah", EAGER, NOW)
        self.assertEqual(self.store.get_goal(gid)["template"], "remember")
        self.store.abandon_goal(gid)
        gid = own_goals.consider("sarah", {"recreation": 1.0}, NOW)
        self.assertEqual(self.store.get_goal(gid)["template"], "what-plays")

    def test_nothing_below_every_minimum(self):
        self.assertIsNone(own_goals.consider("sarah", {"purpose": 0.69, "explore": 0.39}, NOW))

    def test_user_work_prevents_one_but_paused_or_blocked_work_does_not(self):
        gid = self.store.create_goal("User job")
        self.assertIsNone(own_goals.consider("sarah", EAGER, NOW))
        self.store.set_fields(gid, paused=True)
        first = own_goals.consider("sarah", EAGER, NOW)
        self.assertIsNotNone(first)
        self.store.abandon_goal(first)
        self.store.set_fields(gid, paused=False)
        self.store.mark_blocked(gid, "waiting")
        self.assertIsNotNone(own_goals.consider("sarah", EAGER, NOW))

    def test_only_one_open_three_a_day_and_cooldown(self):
        made = []
        for hour in range(6):
            gid = own_goals.consider("sarah", EAGER, NOW + timedelta(hours=hour))
            self.assertIsNone(own_goals.consider("sarah", EAGER, NOW + timedelta(hours=hour)))
            if gid:
                made.append(self.store.get_goal(gid)["template"])
                self.store.abandon_goal(gid)
        self.assertEqual(len(made), 3)
        self.assertEqual(len(set(made)), 3, "a cooling template was repeated")
        self.assertIsNotNone(own_goals.consider("sarah", EAGER, NOW + timedelta(days=1)))

    def test_operator_stop_prevents_one(self):
        operator_stop.stop("fixture")
        self.assertIsNone(own_goals.consider("sarah", EAGER, NOW))

    def test_model_tools_cannot_set_runtime_fields(self):
        for name in ("create_goal", "update_goal", "add_active_goal"):
            names = set(inspect.signature(getattr(goal_tools, name)).parameters)
            self.assertFalse(names & {"origin", "paused", "checkpoint", "extra"}, name)

    def test_old_records_are_untouched(self):
        gid = self.store.create_goal("Plain")
        self.assertFalse(set(self.store.get_goal(gid)) & {"origin", "paused", "checkpoint"})
        self.assertEqual(self.store.create_goal("Plain"), gid)

    def test_satisfying_tools_are_cloud_safe_observe_tools(self):
        from modules.soul.action_proposals.action_proposals import get_risk_category
        from modules.tools import tool_orchestrator as orchestrator
        from modules.tools.init_tools import register_all_tools
        from modules.tools.tool_registry import registry
        register_all_tools()
        kept_local = (set(orchestrator.LOCAL_ONLY_TOOLS) | orchestrator.COMMAND_TOOLS
                      | orchestrator.BROWSER_PAGE_TOOLS)
        self.assertTrue(5 <= len(own_goals.TEMPLATES) <= 8)
        self.assertEqual(len({t["id"] for t in own_goals.TEMPLATES}), len(own_goals.TEMPLATES))
        for tool in {tool for t in own_goals.TEMPLATES for tool in t["tools"]}:
            with self.subTest(tool=tool):
                self.assertIn(tool, orchestrator._OBSERVE_ALLOWLIST - kept_local)
                self.assertEqual(get_risk_category(tool), "readonly")
                self.assertIsNotNone(registry.get_tool(tool))

    def test_processes_deciding_at_once_make_one(self):
        code = ("import sys, time\nfrom datetime import datetime\n"
                "from modules.soul.goals import own_goals\n"
                "time.sleep(max(0, float(sys.argv[1]) - time.time()))\n"
                "own_goals.consider('sarah', {'purpose': 1.0}, datetime(2027, 1, 4, 9))\n")
        start = str(datetime.now().timestamp() + 1.5)
        workers = [subprocess.Popen([sys.executable, "-B", "-c", code, start], cwd=ROOT)
                   for _ in range(6)]
        self.assertEqual([w.wait(timeout=30) for w in workers], [0] * 6)
        self.assertEqual(len(self.mine()), 1)


class FinishTests(Case):
    TOOL = "list_failed_services"

    async def one_round(self, result, *replies):
        machine, state = self.machine(*replies)
        with patch("modules.tools.executor.executor.execute", AsyncMock(return_value=result)):
            self.assertTrue(await machine._do_reflection())
        return state

    async def test_a_satisfying_tool_completes_it_and_eases_boredom(self):
        from modules.tools.init_tools import register_all_tools
        register_all_tools()
        gid = self.store.create_goal("x", origin="self", template="failed-services", priority=1)
        state = await self.one_round("none failed", use(self.TOOL), final("all well"))
        goal = self.store.get_goal(gid)
        self.assertEqual(goal["status"], "completed")
        self.assertEqual(goal["checkpoint"]["tools"], [self.TOOL])
        self.assertAlmostEqual(state.needs.boredom, 0.8)

    async def test_an_error_or_no_tool_gives_up_after_three_rounds(self):
        from modules.tools.init_tools import register_all_tools
        register_all_tools()
        gid = self.store.create_goal("x", origin="self", template="failed-services", priority=1)
        await self.one_round("Error: no systemd", use(self.TOOL), final("could not look"))
        self.assertEqual(self.store.get_goal(gid)["status"], "proposed")
        await self.one_round("", final("thinking"))
        await self.one_round("", final("still thinking"))
        goal = self.store.get_goal(gid)
        self.assertEqual(goal["status"], "abandoned")
        self.assertIn("No check succeeded in 3 rounds.", goal["blockers"])

    async def test_the_runtime_never_finishes_a_user_goal(self):
        gid = self.store.create_goal("mine", status="active")
        for n in range(4):
            await self.one_round("", final(f"thought {n}"))
        self.assertEqual(self.store.get_goal(gid)["status"], "active")

    def test_a_day_old_goal_is_given_up_unless_paused(self):
        gid = own_goals.consider("sarah", EAGER, NOW)
        own_goals.expire("sarah", NOW + timedelta(hours=23))
        self.assertEqual(self.store.get_goal(gid)["status"], "proposed")
        self.store.set_fields(gid, paused=True)
        own_goals.expire("sarah", NOW + timedelta(hours=48))
        self.assertEqual(self.store.get_goal(gid)["status"], "proposed")
        self.store.set_fields(gid, paused=False)
        own_goals.expire("sarah", NOW + timedelta(hours=24))
        self.assertEqual(self.store.get_goal(gid)["status"], "abandoned")

    def test_relief_is_clamped(self):
        gid = self.store.create_goal("x", origin="self", template="failed-services")
        state = MentalState()
        state.needs.boredom = 0.04
        own_goals.settle("sarah", self.store.get_goal(gid), [self.TOOL], 1, state)
        self.assertEqual(state.needs.boredom, 0.0)


class TwoWeekTests(Case):
    def live_hour(self, state, hour, now):
        state.tick(3600)
        if hour in (7, 12, 18):
            state.needs.hunger = state.needs.thirst = 0.1
        if hour == 7:
            state.needs.fatigue = state.needs.exhaustion = 0.1
            state.drives.purpose = 0.5
        if hour % 5 == 0:
            state.needs.boredom = state.drives.recreation = 0.3
        if hour in (9, 20):
            state.drives.social_need = 0.3
        state.drives.calculate_all(state.needs, state.mbti)
        own_goals.expire("sarah", now)
        return own_goals.consider("sarah", state.drives, now)

    def test_fourteen_days_are_varied_and_bounded(self):
        state = MentalState()
        state.mbti.mind = 80
        made, per_day = Counter(), Counter()
        for step in range(14 * 24):
            now = NOW + timedelta(hours=step)
            gid = self.live_hour(state, now.hour, now)
            if gid:
                made[self.store.get_goal(gid)["template"]] += 1
                per_day[now.date()] += 1
            for goal in self.store.list_active(limit=None):
                used = list(own_goals.satisfying_tools(goal)) if sum(made.values()) % 4 else []
                rounds.finish_round("sarah", {"selected": goal, "started": now.isoformat()},
                                    response="ok", ran=used, succeeded=used, mental_state=state)
        print(f"\n14 days of own goals: {dict(made.most_common())}")
        self.assertLessEqual(max(per_day.values()), own_goals.MAX_PER_DAY)
        self.assertGreaterEqual(len(made), 4)
        self.assertLessEqual(max(made.values()), sum(made.values()) / 2)
