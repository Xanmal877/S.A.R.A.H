"""The second independent review: #129 to #132 and the one-correction rule, attacked as one program (#138)."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.store import initial_state
from modules.memory import conversation, local_mark
from modules.memory.forget_quotes import erase_quotes
from modules.memory.persistent_memory import PersistentMemory
from modules.soul.action_proposals import get_action_proposal_store
from modules.reflection import reasons
from modules.soul.goals import goal_selection, rounds, step_edits, step_rounds, steps
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import active_person_id
from modules.soul.mental_state.mental_state import MentalState
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry

SECRET = "Quillon keeps the spare key under the blue pot"


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root, "HOME": self.root}))
        _clear_goal_store_cache()
        self.addCleanup(_clear_goal_store_cache)
        self.store = get_goal_store("sarah")

    def goal(self, title="tidy the shed", **given):
        return self.store.create_goal(title, status="active", **given)

    def add_step(self, goal_id, text="look", check=None):
        step_edits.apply("sarah", "add", goal_id, text=text, after=[], check=check)

    def files_holding(self, words):
        return sorted(str(p.relative_to(self.root)) for p in Path(self.root).rglob("*")
                      if p.is_file() and words.lower().encode() in p.read_bytes().lower())

    def fake_tool(self, name, result="clean"):
        fake = AsyncMock(return_value=result)
        self.enterContext(patch("modules.soul.goals.steps.executor.execute", fake))
        return fake


class CloudBoundary(Case):
    def test_a_marked_goal_gives_a_cloud_round_no_step_or_cancelled_text(self):
        goal_id = self.goal()
        with local_mark.scope(True, True):
            self.add_step(goal_id, SECRET)
        rounds.cancel_round("sarah", {"selected": {"goal_id": goal_id}, "step": 1}, "quiet", [], [])
        self.assertIn(SECRET, rounds.focus_lines("sarah", goal_id, True))
        self.assertNotIn(SECRET, rounds.focus_lines("sarah", goal_id, False))

    async def test_a_cloud_round_does_not_ask_a_check_that_reads_local_data(self):
        fake = self.fake_tool("git_status")
        check = steps.new_step(1, "a", check={"tool": "git_status", "value": "clean"})["check"]
        self.assertIsNone(await steps.run_check("sarah", check, False))
        fake.assert_not_awaited()
        self.assertEqual(await steps.run_check("sarah", check, True), (True, ""))


class ApprovalAndRepeats(Case):
    async def test_a_tampered_check_cannot_run_a_command(self):
        fake = self.fake_tool("run_command")
        check = {"tool": "run_command", "args": {"command": "true"}, "path": "", "want": "lacks", "value": "x"}
        self.assertFalse((await steps.run_check("sarah", check, True))[0])
        fake.assert_not_awaited()

    async def test_a_check_cannot_give_the_executor_its_own_arguments(self):
        fake = self.fake_tool("get_system_info")
        for name in ("timeout_s", "_tool_name"):
            check = {"tool": "get_system_info", "args": {name: 10 ** 9}, "value": "clean"}
            self.assertFalse((await steps.run_check("sarah", check, True))[0])
        fake.assert_not_awaited()

    async def test_a_correction_does_not_open_the_approval_gate(self):
        register_all_tools()
        ran = AsyncMock(return_value="ran")
        client = SimpleNamespace(generate_decision=AsyncMock(side_effect=[
            json.dumps({"tool": "no_such_tool", "args": {}}),
            json.dumps({"tool": "run_command", "args": {"command": "true"}}),
            json.dumps({"final_answer": "done"})]), is_local=True)
        with patch("modules.tools.tool_orchestrator.executor.execute", ran):
            reply = await ToolOrchestrator(client).process_request("do it")
        self.assertEqual(reply, "done")
        ran.assert_not_awaited()


class ApprovedOnce(Case):
    async def test_a_talk_cancelled_during_an_approved_run_never_runs_it_again(self):
        register_all_tools()
        proposals = get_action_proposal_store("sarah")
        proposal = proposals.propose("run_command", {"command": "true"})
        proposals.approve(proposal, actor="operator")
        call = json.dumps({"tool": "run_command", "args": {"command": "true", "proposal_id": proposal}})
        started, ran = asyncio.Event(), []

        async def hang(name, **args):
            ran.append(name)
            started.set()
            await asyncio.Event().wait()

        client = SimpleNamespace(is_local=True, generate_decision=AsyncMock(
            side_effect=[call, call, json.dumps({"final_answer": "done"})]))
        with patch("modules.tools.tool_orchestrator.executor.execute", hang):
            talk = asyncio.create_task(ToolOrchestrator(client).process_request("do it"))
            await asyncio.wait_for(started.wait(), 5)
            talk.cancel()
            await asyncio.gather(talk, return_exceptions=True)
            self.assertEqual(await asyncio.wait_for(ToolOrchestrator(client).process_request("again"), 5), "done")
        self.assertEqual(ran, ["run_command"])


class CutOffTalk(Case):
    async def test_a_failed_request_does_not_use_up_where_we_were(self):
        conversation.save_checkpoint("sarah", "local:operator", "sort the photos", [], "answer it", local=True)
        client = SimpleNamespace(is_local=True, generate_decision=AsyncMock(return_value="Error: no model"))
        token = active_person_id.set("local:operator")
        self.addCleanup(active_person_id.reset, token)
        reply = await ToolOrchestrator(client).process_request("hello")
        self.assertTrue(reply.startswith("Error:"))
        row = conversation.take_checkpoint("sarah", "local:operator", local_model=True)
        self.assertEqual((row or {}).get("asked"), "sort the photos")


class Forgetting(Case):
    def forget(self):
        erase_quotes("sarah", [SECRET])

    def test_a_blocker_does_not_keep_the_words_of_a_forgotten_step(self):
        goal_id = self.goal()
        self.add_step(goal_id, SECRET, {"tool": "get_system_info", "value": "zzz"})
        verdict = (self.store.get_goal(goal_id)["steps"][0]["check"], False, "no")
        for _ in range(steps.MAX_FAILURES):
            step_rounds.record("sarah", goal_id, 1, verdict)
        self.assertEqual(self.store.get_goal(goal_id)["status"], "blocked")
        self.forget()
        self.assertEqual(self.files_holding(SECRET), [])
        self.assertTrue(self.store.get_goal(goal_id)["blockers"][0].startswith(step_edits.BLOCKER))

    def test_a_shortened_cancelled_place_is_forgotten_too(self):
        long = "x " * 45 + SECRET
        goal_id = self.goal()
        self.add_step(goal_id, long)
        rounds.cancel_round("sarah", {"selected": {"goal_id": goal_id}, "step": 1}, "quiet", [], [])
        erase_quotes("sarah", [long])
        self.assertEqual(self.files_holding("x x x x x"), [])

    def test_a_check_that_quotes_a_forgotten_memory_goes(self):
        goal_id = self.goal()
        self.add_step(goal_id, "look", {"tool": "retrieve_facts", "args": {"query": SECRET}, "value": SECRET})
        self.forget()
        self.assertEqual(self.files_holding(SECRET), [])
        self.assertEqual(self.store.get_goal(goal_id)["steps"][0]["check"], steps.OWNER)

    def test_a_damaged_saved_note_file_does_not_stop_the_other_copies_going(self):
        goal_id = self.goal()
        self.add_step(goal_id, SECRET)
        Path(PersistentMemory(character_id="sarah").storage_path).write_text("{damaged")
        with self.assertRaises(ValueError):
            self.forget()
        self.assertNotIn(SECRET, json.dumps(self.store.get_goal(goal_id)))

    def test_every_text_store_of_the_sprint_loses_the_canary(self):
        goal_id = self.goal()
        self.add_step(goal_id, SECRET)
        rounds.cancel_round("sarah", {"selected": {"goal_id": goal_id}, "step": 1}, "quiet", [], [])
        conversation.save_checkpoint("sarah", "local:operator", SECRET, [], "answer it")
        conversation.record_turn("sarah", "local:operator", SECRET, "noted")
        PersistentMemory(character_id="sarah").store("note", SECRET)
        self.forget()
        self.assertEqual(self.files_holding(SECRET), [])


class Reasons(Case):
    def events(self, *names):
        with edit_state("sarah") as state:
            state["events"] = {f"service-failed|{name}": {} for name in names}

    def test_a_second_event_keeps_its_turn(self):
        self.events("aaa.service", "bbb.service")
        told = ""
        for _ in range(3):
            reason = reasons.decide("sarah", None, True)
            if reason and reason.kind == "event":
                told += reason.text
                reasons.thought("sarah", reason)
        self.assertIn("aaa.service", told)
        self.assertIn("bbb.service", told)
        self.assertNotEqual(getattr(reasons.decide("sarah", None, True), "kind", None), "event")

    def test_what_he_said_is_not_swallowed_by_an_event(self):
        reasons.thought("sarah", reasons.Reason("free", "free", "x"), datetime.now() - timedelta(minutes=5))
        conversation.record_turn("sarah", "local:operator", "water the basil", "ok")
        self.events("aaa.service")
        first = reasons.decide("sarah", None, True)
        self.assertEqual(first.kind, "event")
        reasons.thought("sarah", first)
        second = reasons.decide("sarah", None, True)
        self.assertEqual(second.kind, "said")
        reasons.thought("sarah", second)
        self.assertIsNone(reasons.decide("sarah", None, True))

    def test_wrong_types_in_the_round_memory_do_not_end_every_round(self):
        bad = ({"thinking": []}, {"thinking": {"seen": 5, "resting": [], "last": "x", "days": []}},
               {"thinking": {"resting": {"a": 1}, "days": {"2026-01-01": 3}}},
               {"events": ["x"]}, {"events": {"no-bar": {}}})
        for given in bad:
            with self.subTest(given=given):
                with edit_state("sarah") as state:
                    state.pop("thinking", None)
                    state.pop("events", None)
                    state.update(given)
                reason = reasons.decide("sarah", None, True)
                reasons.note("sarah", "free")
                reasons.rest("sarah", reasons.Reason("free", "free", "x"))
                reasons.thought("sarah", reason or reasons.Reason("free", "free", "x"))


class WrongTypes(Case):
    def test_malformed_steps_are_refused_like_any_bad_goal_record(self):
        goal_id = self.goal()
        saved = json.loads(Path(self.store.storage_path).read_text())
        for bad in ("abc", [1], [{"id": 1}], [{"id": "1", "text": "t", "state": "open", "after": 3,
                                               "check": "owner", "failures": 0, "reason": ""}]):
            with self.subTest(bad=bad):
                saved["goals"][goal_id]["steps"] = bad
                Path(self.store.storage_path).write_text(json.dumps(saved))
                with self.assertRaises(ValueError):
                    goal_selection.select_goal("sarah")

    def test_a_snapshot_with_malformed_steps_is_refused(self):
        from modules.snapshot import content
        goal = {"title": "t", "history": [], "steps": "abc"}
        self.assertFalse(content._goals({"goals": {"g": goal}}))
        self.assertTrue(content._goals({"goals": {"g": {**goal, "steps": [steps.new_step(1, "a")]}}}))

    def test_a_malformed_conversation_checkpoint_does_not_stop_forgetting(self):
        conversation.record_turn("sarah", "local:operator", SECRET, "noted")
        path = Path(self.root, "state", "sarah", "conversations.json")
        for bad in ([], {"local:operator": 3}, {"local:operator": {"at": "x"}}):
            with self.subTest(bad=bad):
                path.write_text(json.dumps({**json.loads(path.read_text()), "checkpoints": bad}))
                erase_quotes("sarah", [SECRET])
                conversation.save_checkpoint("sarah", "local:operator", "hello", [], "answer it")
                self.assertEqual(self.files_holding(SECRET), [])

    def test_a_bad_request_on_disk_does_not_stop_her_home(self):
        home = load_home()
        life = InnerLife(home, initial_state(home))
        for bad in ({"seq": 1}, {"seq": 2, "action": "fly"}, {"seq": 3, "action": ["x"]}):
            with self.subTest(bad=bad):
                life.state["asked"] = bad
                life.tick(1.0, MentalState())


if __name__ == "__main__":
    unittest.main()
