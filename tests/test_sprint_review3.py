"""The third independent review: #133 to #142 attacked as one program (#143)."""
import functools
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from modules.memory import forget_quotes
from modules.memory.person_profile_tools import set_person_consent_boundary
from modules.memory.provenance import caller_words
from modules.context import character_scope
from modules.soul import persistence
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import family
from modules.soul.goals import roots
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.mental_state import owner
from modules.soul.mental_state.mental_state import MentalState
from modules.soul.person_profiles import get_person_profile_store, relationship
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry

ME = "local:operator"
CANARY = "zanzibarquokka"


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": str(self.root), "HOME": str(self.root)}))
        _clear_goal_store_cache()
        self.addCleanup(_clear_goal_store_cache)
        self.people = get_person_profile_store("sarah")

    def say(self, words):
        token = caller_words.set((words,))
        self.addCleanup(caller_words.reset, token)

    def profile(self, **extra):
        row = {"person_id": ME, "display_name": "K", "relationship_notes": [], "preferences": {},
               "consent_boundaries": {}, "provenance": [], **extra}
        path = Path(self.people.storage_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "people": {ME: row}}))


class Consent(Case):
    def after(self, words):
        self.people.set_consent_boundary(ME, "photos", "no", source="operator", source_kind="user_stated")
        self.say(words)
        set_person_consent_boundary(ME, "photos", "yes", source_kind="user_stated")
        return self.people.get_consent_boundary(ME, "photos")["value"]

    def test_a_yes_that_is_not_a_permission_loosens_nothing(self):
        for words in ("Yes, delete the photos.", "I doubt photos yes is right.", "Is it yes for photos.",
                      "I'm unsure whether photos yes.", "She wrote: photos yes.", "Mum says this:\nphotos yes"):
            with self.subTest(words=words):
                self.assertEqual(self.after(words), "no")

    def test_a_plain_permission_still_counts_at_once(self):
        for words in ("Yes, you may use my photos.", "Thanks. Photos are OK, yes!"):
            with self.subTest(words=words):
                self.assertEqual(self.after(words), "yes")


class RunsOnce(Case):
    def setUp(self):
        super().setUp()
        register_all_tools()
        self.ran = []
        tool = registry.get_tool("create_goal")

        @functools.wraps(tool["func"])
        def create_goal(**args):
            self.ran.append(args)
            return "Created."
        self.enterContext(patch.dict(tool, {"func": create_goal}))

    async def ask(self, *decisions):
        client = AsyncMock(is_local=True)
        client.generate_decision.side_effect = [json.dumps(row) for row in decisions]
        with character_scope("sarah", ME):
            reply = await ToolOrchestrator(client).process_request("go ahead")
        return reply, client.generate_decision

    async def test_a_tool_called_in_the_last_step_does_not_run(self):
        store = get_action_proposal_store("sarah")
        with character_scope("sarah", ME):
            number = store.propose("create_goal", {"title": "x"})
        store.approve(number)
        look = {"tool": "list_active_goals", "args": {}}
        reply, _ = await self.ask(look, look, look, look,
                                  {"tool": "create_goal", "args": {"title": "x", "proposal_id": number}})
        self.assertTrue(reply.startswith("Error:"))
        self.assertEqual((self.ran, store.get(number)["status"]), ([], "approved"))

    async def test_a_wrong_guess_is_told_the_name_of_the_approved_tool(self):
        store = get_action_proposal_store("sarah")
        with character_scope("sarah", ME):
            number = store.propose("create_goal", {"title": "x"})
        store.approve(number)
        _, model = await self.ask({"tool": "create_goal", "args": {"title": "y", "proposal_id": number}},
                                  {"final_answer": "done"})
        self.assertIn("call create_goal with exactly", model.await_args_list[1].args[0])


class PausedFamily(Case):
    def test_dropping_a_paused_goal_does_not_start_the_ones_under_it(self):
        store = get_goal_store("sarah")
        parent = store.create_goal("move house", status="active", source="t")
        child = store.create_goal("book the van", status="active", source="t")
        family.under(store, child, parent, "operator")
        store.set_fields(parent, audit_actor="operator", paused=True, paused_at="2027-01-01T00:00:00")
        store.abandon_goal(parent, "not now", audit_actor="operator")
        self.assertTrue(store.get_goal(child).get("paused"))


class Forgetting(Case):
    def test_her_note_about_him_goes_with_the_forgotten_words(self):
        identity = get_identity_state("sarah")
        identity.add_relationship_note(f"likes {CANARY}")
        identity.add_relationship_note("likes rain")
        forget_quotes.erase_quotes("sarah", [CANARY])
        self.assertEqual([row["note"] for row in identity.relationship_notes], ["likes rain"])

    def test_a_damaged_profile_does_not_stop_forgetting(self):
        for extra in ({"waiting": CANARY}, {"waiting": [{}]}, {"history": [1]}, {"preferences": {"a": CANARY}}):
            with self.subTest(extra=extra):
                self.profile(**extra)
                forget_quotes.erase_quotes("sarah", [CANARY])
                self.assertNotIn(CANARY, Path(self.people.storage_path).read_text())


class Damaged(Case):
    def test_a_damaged_relationship_does_not_stop_a_talk(self):
        for bad in ("x", {"events": [], "older": {}, "contact": {"day": "nope"}}, {"events": [1]}):
            with self.subTest(bad=bad):
                self.profile(relationship=bad)
                self.assertEqual(relationship.tone_line(self.people.get_profile(ME)), "")
                self.assertEqual(relationship.described(self.people.get_profile(ME)), [])
                relationship.talked("sarah", ME, False)
                self.assertIn("talked today", relationship.tone_line(self.people.get_profile(ME)))

    def test_an_unreadable_boundary_reads_as_no(self):
        self.profile(consent_boundaries={"photos": "x"})
        self.assertIn("photos = no", self.people.summary(ME))

    def test_a_correction_with_a_list_for_a_name_does_not_stop_the_start(self):
        MentalState().startup(False, {"corrections": [{"name": [], "value": 1, "seq": 1}]})

    def test_the_mood_can_be_set_over_damaged_requests(self):
        path = Path(persistence._state_path("sarah"))
        path.parent.mkdir(parents=True, exist_ok=True)
        for bad in ({"corrections": [{}]}, {"corrections": "x"}, {"corrected": "a"}):
            with self.subTest(bad=bad):
                path.write_text(json.dumps(bad))
                self.assertTrue(owner.set_value("sarah", "boredom", 0.5, "why")[0])

    def test_damaged_event_memory_does_not_end_her_own_goals(self):
        for bad in ("x", [1], {"nobar": True}):
            with self.subTest(bad=bad):
                with edit_state("sarah") as state:
                    state["events"] = bad
                roots.tend("sarah", MentalState(), observe=lambda c: {"disk-low": {}})
                with edit_state("sarah") as state:
                    self.assertEqual(state["events"], {})

    def test_a_goal_with_a_wrong_typed_cause_is_refused_like_any_bad_record(self):
        store = get_goal_store("sarah")
        goal_id = store.create_goal("look", status="active", source="t")
        data = json.loads(Path(store.storage_path).read_text())
        for field in ("cause", "question", "worth"):
            with self.subTest(field=field):
                data["goals"][goal_id][field] = "x"
                Path(store.storage_path).write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    store.list_goals()
                del data["goals"][goal_id][field]


if __name__ == "__main__":
    unittest.main()
