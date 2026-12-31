import asyncio
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from mainAgent import SarahStateMachine

from modules import operator_stop, quiet_hours
from modules.memory import conversation
from modules.memory.forget_quotes import erase_quotes
from modules.soul.goals import cancel, controls, step_edits, steps
from modules.soul.goals.goals import get_goal_store, _clear_goal_store_cache
from modules.soul.identity_state.identity_state import active_person_id
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": home.name, "HOME": home.name})
        env.start()
        self.addCleanup(env.stop)
        _clear_goal_store_cache()
        self.addCleanup(_clear_goal_store_cache)
        self.store = get_goal_store("sarah")


class StepData(Base):
    def test_circle_unknown_and_too_many_are_refused(self):
        with self.assertRaisesRegex(ValueError, "circle"):
            steps.validate([steps.new_step(1, "a", [2]), steps.new_step(2, "b", [1])])
        with self.assertRaisesRegex(ValueError, "no step 9"):
            steps.validate([steps.new_step(1, "a", [9])])
        with self.assertRaisesRegex(ValueError, "at most 12"):
            steps.validate([steps.new_step(n, "a") for n in range(1, 14)])

    def test_a_check_may_only_read(self):
        with self.assertRaisesRegex(ValueError, "read-only"):
            steps.new_step(1, "a", check={"tool": "run_command", "value": "x"})

    def test_first_workable_step_waits_for_nothing(self):
        rows = [steps.new_step(1, "a", [2]), steps.new_step(2, "b")]
        self.assertEqual(steps.workable(rows)["id"], 2)
        rows[1]["state"] = "skipped"
        self.assertEqual(steps.workable(rows)["id"], 1)

    def test_judge_reads_the_structured_result(self):
        check = steps.new_step(1, "a", check={"tool": "get_system_info", "path": "memory.percent",
                                              "want": "below", "value": 90})["check"]
        self.assertTrue(steps.judge(check, {"memory": {"percent": 40}})[0])
        self.assertFalse(steps.judge(check, {"memory": {"percent": 95}})[0])
        self.assertFalse(steps.judge(check, {})[0])
        lacks = dict(check, path="", want="lacks", value="nginx")
        self.assertFalse(steps.judge(lacks, "Error (code 1): no")[0])

    def test_old_goal_loads_without_steps(self):
        goal_id = self.store.create_goal("old one")
        self.assertNotIn("steps", self.store.get_goal(goal_id))


class OperatorSteps(Base):
    def setUp(self):
        super().setUp()
        self.goal = self.store.create_goal("tidy the backups", status="active")

    def edit(self, action, **given):
        return step_edits.apply("sarah", action, self.goal, **given)

    def rows(self):
        return self.store.get_goal(self.goal)["steps"]

    def test_add_move_tick_remove_and_listing(self):
        self.edit("add", text="find them")
        self.edit("add", text="sort them", after=[1])
        self.edit("move", number=2, position=1)
        self.assertEqual([s["id"] for s in self.rows()], [2, 1])
        self.edit("tick", number=1)
        self.assertIn("1 of 2 steps done", "\n".join(controls.listing("sarah")))
        self.edit("remove", number=1)
        self.assertEqual(self.rows()[0]["after"], [])
        with self.assertRaises(ValueError):
            self.edit("tick", number=9)

    def test_the_panel_says_steps_without_tool_names(self):
        from modules.panel import views
        check = {"tool": "get_system_info", "want": "contains", "value": "ok"}
        for given in ({"text": "look", "check": check}, {"text": "copy", "after": [1]}, {"text": "compare", "after": [2]}):
            step_edits.apply("sarah", "add", self.goal, **given)
        self.assertEqual(views._steps(self.store.get_goal(self.goal)).splitlines(), [
            "1. look - next, she checks it herself", "2. copy - after step 1", "3. compare - after step 2"])
        step_edits.apply("sarah", "tick", self.goal, number=1)
        self.assertEqual(views._steps(self.store.get_goal(self.goal)).splitlines()[:2],
                         ["1. look - done", "2. copy - you decide when it is done"])

    def test_her_steps_for_his_goal_wait_for_him(self):
        answer = 'Looked.\nSTEPS: [{"text": "count"}, {"text": "report", "after": [1]}]'
        step_edits.take_proposal("sarah", self.goal, answer, True)
        self.assertIsNone(steps.workable(self.rows()))
        self.edit("accept")
        self.assertEqual(steps.workable(self.rows())["id"], 1)

    def test_her_own_goal_takes_them_at_once_and_refuses_writes(self):
        mine = self.store.create_goal("look around", status="active", origin="self")
        step_edits.take_proposal("sarah", mine, 'STEPS: [{"text": "x", "check": '
                                 '{"tool": "run_command", "value": "a"}}]', True)
        self.assertNotIn("steps", self.store.get_goal(mine))
        step_edits.take_proposal("sarah", mine, 'STEPS: [{"text": "look"}]', True)
        self.assertEqual(steps.workable(self.store.get_goal(mine)["steps"])["id"], 1)

    def test_cloud_model_cannot_probe_local_data(self):
        answer = ('STEPS: [{"text": "x", "check": {"tool": "search_files", '
                  '"args": {"query": "q"}, "value": "secret"}}]')
        step_edits.take_proposal("sarah", self.goal, answer, False)
        self.assertNotIn("steps", self.store.get_goal(self.goal))


class FakeModel:
    is_local = True
    route = "local"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    async def generate_decision(self, prompt):
        self.asked.append(prompt)
        answer = self.answers.pop(0) if self.answers else {"final_answer": "looked"}
        if callable(answer):
            answer = await answer()
        return json.dumps(answer)


def machine(model):
    made = SarahStateMachine.__new__(SarahStateMachine)
    mental = SimpleNamespace(drives={}, needs=None, get_summary=lambda: "calm")
    soul = SimpleNamespace(mental_state=mental, identity=SimpleNamespace(summary=lambda: "me"))
    made.agent = SimpleNamespace(character_id="sarah", characterName="Sarah", soul=soul, currentTask="")
    made.llm_client = model
    made.observe_events = lambda character: {}
    made.screen_watcher = SimpleNamespace(get_summary=lambda: None)
    made.hive_core = None
    made.observation_module = SimpleNamespace(_body_state=lambda agent: "")
    made.reflection_scheduler = None
    made.orchestrator_timeout_s = 30.0
    return made


class Rounds(Base):
    def setUp(self):
        super().setUp()
        register_all_tools()
        self.goal = self.store.create_goal("keep the unit up", status="active")
        self.output = "nginx failed"
        tool = registry.get_tool("list_failed_services")
        fake = patch.dict(tool, {"func": lambda: self.output})
        fake.start()
        self.addCleanup(fake.stop)
        step_edits.apply("sarah", "add", self.goal, text="no failed nginx", check={
            "tool": "list_failed_services", "want": "lacks", "value": "nginx"})

    def saved(self):
        return self.store.get_goal(self.goal)

    async def test_saying_done_is_not_done_and_two_failures_block(self):
        round_ = machine(FakeModel({"final_answer": "step 1 is done"}))
        self.assertTrue(await round_._do_reflection())
        self.assertIn("this round is about step 1.", round_.llm_client.asked[0])
        step = self.saved()["steps"][0]
        self.assertEqual((step["state"], step["failures"]), ("failed", 1))
        await machine(FakeModel())._do_reflection()
        goal = self.saved()
        self.assertEqual(goal["status"], "blocked")
        self.assertIn("needs you at step 1", goal["blockers"][0])
        step_edits.apply("sarah", "retry", self.goal, number=1)
        self.assertEqual((self.saved()["status"], self.saved()["blockers"]), ("active", []))

    async def test_a_passed_check_finishes_the_step(self):
        self.output = "0 loaded units listed."
        await machine(FakeModel())._do_reflection()
        self.assertEqual(self.saved()["steps"][0]["state"], "done")


    async def test_a_check_from_a_changed_file_can_only_read(self):
        ran = []
        bad = {"tool": "run_command", "args": {"command": "true"}, "path": "", "want": "contains", "value": "ok"}
        self.store.edit_steps(self.goal, lambda g: g["steps"][0].update(check=bad), audit_actor="test")
        with patch.dict(registry.get_tool("run_command"), {"func": lambda **kwargs: ran.append(kwargs) or "ok"}):
            await machine(FakeModel())._do_reflection()
        self.assertEqual((ran, self.saved()["steps"][0]["state"]), ([], "failed"))

    async def test_a_cloud_models_check_does_not_see_what_is_kept_here(self):
        from modules.memory import local_mark
        seen = []
        tool = registry.get_tool("retrieve_facts")
        with patch.dict(tool, {"func": lambda **kwargs: seen.append(local_mark.cloud()) or "none"}):
            step_edits.apply("sarah", "remove", self.goal, number=1)
            step_edits.apply("sarah", "add", self.goal, text="look", check={
                "tool": "retrieve_facts", "want": "contains", "value": "x"})
            for local in (True, False):
                model = FakeModel()
                model.is_local = local
                await machine(model)._do_reflection()
        self.assertEqual(seen, [False, True])

    async def test_the_line_with_her_steps_is_not_part_of_her_thought(self):
        step_edits.apply("sarah", "remove", self.goal, number=1)
        made, told = machine(FakeModel({"final_answer": 'I will look first.\nSTEPS: [{"text": "look"}]'})), []
        made._report_reflection = lambda text, decision: told.append(text)
        await made._do_reflection()
        self.assertEqual(told, ["I will look first."])
        self.assertEqual(self.saved()["checkpoint"]["inference"], "I will look first.")
        self.assertEqual(self.saved()["steps"][0]["text"], "look")


class Cancelling(Base):
    """A slow fake model and a slow fake tool: nothing is written after the cancel."""

    def setUp(self):
        super().setUp()
        register_all_tools()
        self.goal = self.store.create_goal("watch the units", status="active", next_action="list them")
        self.ran = []
        self.gate = asyncio.Event()
        self.entered = asyncio.Event()

        async def slow_tool():
            self.entered.set()
            await self.gate.wait()
            self.ran.append("tool")
            return "0 loaded units listed."

        tool = registry.get_tool("list_failed_services")
        for fake in (patch.dict(tool, {"func": slow_tool}), patch.object(cancel, "POLL_S", 0.01)):
            fake.start()
            self.addCleanup(fake.stop)

    async def slow_answer(self):
        self.entered.set()
        await self.gate.wait()
        return {"final_answer": "too late"}

    async def cancel_during(self, model, how):
        made = machine(model)
        made._report_reflection = lambda *args: self.fail("reported after a cancel")
        task = asyncio.create_task(made._do_reflection())
        await asyncio.wait_for(self.entered.wait(), 5)
        how()
        await asyncio.sleep(0.05)
        return task

    def checkpoint(self):
        return self.store.get_goal(self.goal)["checkpoint"]

    async def test_every_reason_cancels_at_the_model_call(self):
        for how, undo in (
                (lambda: controls.apply("sarah", "pause", self.goal), lambda: controls.apply("sarah", "resume", self.goal)),
                (lambda: operator_stop.stop("enough"), operator_stop.resume),
                (lambda: quiet_hours.focus_on(1), quiet_hours.focus_off),
                (lambda: self.store.create_goal("urgent", status="active", priority=5),
                 lambda: None)):
            self.entered.clear()
            task = await self.cancel_during(FakeModel(self.slow_answer), how)
            self.assertIsNone(await asyncio.wait_for(task, 5))
            self.assertEqual(self.checkpoint()["cancelled"]["next"], "list them")
            self.assertEqual(self.checkpoint()["rounds"], 0)
            undo()

    async def test_unfocus_cancels(self):
        controls.apply("sarah", "focus", self.goal)
        task = await self.cancel_during(FakeModel(self.slow_answer),
                                        lambda: controls.apply("sarah", "unfocus"))
        self.assertIsNone(await asyncio.wait_for(task, 5))
        self.assertEqual(self.checkpoint()["cancelled"]["why"], "the focus changed")

    async def test_started_tool_ends_is_recorded_and_no_further_call_follows(self):
        model = FakeModel({"tool": "list_failed_services", "args": {}})
        task = await self.cancel_during(model, lambda: controls.apply("sarah", "pause", self.goal))
        self.assertFalse(task.done())
        self.gate.set()
        self.assertIsNone(await asyncio.wait_for(task, 5))
        self.assertEqual((self.ran, len(model.asked)), (["tool"], 1))
        self.assertEqual(self.checkpoint()["tools"], ["list_failed_services"])
        controls.apply("sarah", "resume", self.goal)
        again = machine(FakeModel())
        await again._do_reflection()
        self.assertIn("the last round was cancelled", again.llm_client.asked[0])
        self.assertIn("we were at: list them", again.llm_client.asked[0])
        self.assertNotIn("cancelled", self.checkpoint())

    async def test_cancelled_task_does_not_kill_the_tool(self):
        task = await self.cancel_during(FakeModel({"tool": "list_failed_services", "args": {}}),
                                        lambda: None)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.checkpoint()["cancelled"]["running"], ["list_failed_services"])
        self.gate.set()
        await asyncio.sleep(0.05)
        self.assertEqual(self.checkpoint()["tools"], ["list_failed_services"])
        self.assertEqual(self.checkpoint()["cancelled"]["running"], [])


class TalkCheckpoint(Base):
    ASKED = "please sort the holiday photographs"

    def setUp(self):
        super().setUp()
        token = active_person_id.set("local:operator")
        self.addCleanup(active_person_id.reset, token)

    async def cut_off(self):
        entered = asyncio.Event()

        async def hang():
            entered.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(ToolOrchestrator(FakeModel(hang)).process_request(self.ASKED))
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def talk(self, model=None):
        model = model or FakeModel()
        await ToolOrchestrator(model).process_request("hello")
        return model.asked[0]

    async def test_offered_once(self):
        await self.cut_off()
        first = await self.talk()
        self.assertIn("[WHERE WE WERE]", first)
        self.assertIn(self.ASKED, first)
        self.assertNotIn("[WHERE WE WERE]", await self.talk())

    async def test_gone_after_a_day_forgettable_and_kept_from_a_cloud_model(self):
        await self.cut_off()
        cloud = FakeModel()
        cloud.is_local = False
        self.assertNotIn(self.ASKED, await self.talk(cloud))
        with patch.object(conversation, "now", lambda: __import__("time").time() + conversation.MAX_AGE_S):
            self.assertNotIn("[WHERE WE WERE]", await self.talk())
        await self.cut_off()
        erase_quotes("sarah", ["holiday photographs"])
        self.assertNotIn("[WHERE WE WERE]", await self.talk())

    async def test_goal_checkpoint_is_forgettable(self):
        goal = self.store.create_goal("x", status="active", next_action="sort the holiday photographs")
        from modules.soul.goals.rounds import cancel_round
        cancel_round("sarah", {"selected": {"goal_id": goal}}, "quiet", [], [])
        erase_quotes("sarah", ["holiday photographs"])
        self.assertEqual(self.store.get_goal(goal)["checkpoint"]["cancelled"]["next"], "[forgotten]")


if __name__ == "__main__":
    unittest.main()
