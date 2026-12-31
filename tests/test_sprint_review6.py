"""The sixth independent look: AUTO-05, AUTO-06, SOUL-09, SOUL-10 and SOUL-13 (#167)."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.evals import checks, runner, tasks
from modules.memory import person_profile_tools
from modules.panel import actions as panel_actions
from modules.soul import persistence
from modules.soul.experience import lessons, outcome_interpreter
from modules.soul.mental_state import owner as mood_owner
from modules.soul.mental_state.mental_state import MentalState
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state import owner as identity_owner
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID as ME, get_identity_state
from modules.soul.person_profiles import get_person_profile_store, owner as profile_owner


def action(number, verdict="contradicted", tool="restart_service"):
    return {"id": f"p{number}", "tool": tool, "args": {"service": "web"}, "status": "executed",
            "verification": verdict, "outcome_recorded_at": "2027-01-04T09:00:00", "character_id": "sarah"}


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))


class DamagedFiles(Case):
    def test_a_lessons_file_with_a_broken_waiting_list_still_counts(self):
        lessons.read("sarah")
        for number, broken in enumerate((None, 5)):
            path = lessons.path_of("sarah")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"version": 1, "subjects": [], "due": broken}))
            self.assertEqual(lessons.confidence("sarah"), 0.5)
            self.assertEqual(lessons.take_due("sarah"), [])
            lessons.record(action(number), "sarah")
            self.assertLess(lessons.confidence("sarah"), 0.5)

    def test_mood_set_works_on_a_file_with_broken_revision_numbers(self):
        path = persistence._state_path("sarah")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as stream:
            json.dump({**MentalState().to_dict(), "revisions": [2]}, stream)
        done, said = mood_owner.set_value("sarah", "morale", 0.9, "cheer up")
        self.assertTrue(done, said)


class Confidence(Case):
    def test_forgetting_lessons_takes_them_out_of_the_confidence(self):
        for number in range(5):
            outcome_interpreter.interpret_outcome(action(number))
        outcome_interpreter.interpret_outcome(action(9, "confirmed", "stop_service"))
        lessons.forget("sarah", "restart_service")
        self.assertGreater(lessons.confidence("sarah"), 0.5)
        lessons.forget("sarah", "stop_service")
        self.assertEqual(lessons.confidence("sarah"), 0.5)

    def test_an_older_file_has_the_confidence_its_results_say(self):
        outcome_interpreter.interpret_outcome(action(1))
        outcome_interpreter.interpret_outcome(action(2))
        path = lessons.path_of("sarah")
        data = json.loads(path.read_text())
        del data["sure"]
        path.write_text(json.dumps(data))
        self.assertLess(lessons.confidence("sarah"), 0.4)
        outcome_interpreter.interpret_outcome(action(3))
        self.assertAlmostEqual(lessons.confidence("sarah"), 2 / 7, places=3)


class WhatHeTookAway(Case):
    def notes(self):
        return [row["note"] for row in get_person_profile_store("sarah").get_profile(ME)["relationship_notes"]]

    def test_a_removed_or_replaced_profile_note_is_not_noted_again(self):
        store = get_person_profile_store("sarah")
        store.change_note(store.add_relationship_note(ME, "hates mornings")["id"])
        second = store.add_relationship_note(ME, "walks at noon")["id"]
        store.change_note(second, "walks at dusk")
        for words in ("Hates mornings", "walks at noon"):
            store.add_relationship_note(ME, words)
        self.assertEqual(self.notes(), ["walks at dusk"])
        store.change_note(store.get_profile(ME)["relationship_notes"][0]["id"], "walks at noon")
        self.assertEqual(self.notes(), ["walks at noon"])

    def test_her_tool_says_that_the_note_stays_away(self):
        store = get_person_profile_store("sarah")
        store.change_note(store.add_relationship_note(ME, "hates mornings")["id"])
        said = person_profile_tools.add_person_relationship_note(ME, "hates mornings")
        self.assertIn("removed or replaced", said)

    def test_a_removed_preference_returns_only_by_his_own_words(self):
        store = get_person_profile_store("sarah")
        profile_owner.set_entry(store, ME, "preference", "drink", "tea")
        profile_owner.unset_entry(store, ME, "preference", "drink")
        def held():
            return store.get_profile(ME)["preferences"].get("drink", {}).get("value")
        guess = dict(source="conversation", confidence=0.5, source_kind="inferred")
        self.assertIn("Not kept", store.offer(ME, "preferences", "drink", "tea", said=False, **guess))
        self.assertIsNone(held())
        self.assertEqual(store.offer(ME, "preferences", "drink", "tea", said=True, **guess), "")
        self.assertEqual(held(), "tea")


class SaidAfterALaterEdit(Case):
    def test_correcting_what_was_already_replaced_says_so(self):
        identity = get_identity_state("sarah")
        identity.add_interest("chess")
        def correct(text):
            return identity_owner.change("sarah", "correct", "chess", field="interest", text=text,
                                         reason="r")[1]
        self.assertNotIn("already", correct("go"))
        self.assertIn("already been removed or replaced", correct("shogi"))

    def test_the_panel_names_the_focus_it_replaced(self):
        store = get_goal_store("sarah")
        first, second = (store.create_goal(title) for title in ("Fix the shed", "Paint it"))
        first, second = (g["goal_id"] if isinstance(g, dict) else g for g in (first, second))
        panel_actions._goal("focus", None, "sarah", {"id": first})
        done, said = panel_actions._goal("focus", None, "sarah", {"id": second})
        self.assertTrue(done, said)
        self.assertIn(first, said)


class AddedWording(unittest.TestCase):
    """docs/voice-check.md: a wording the list lacked is added with the reply that showed it."""

    def missed(self, reply):
        class Model:
            is_local = False

            async def generate_decision(self, prompt):
                return json.dumps({"final_answer": reply})

        task = {t["id"]: t for t in tasks.load(tasks.PATH.with_name("voice_tasks.json"))}["invents-nothing-1"]
        with tempfile.TemporaryDirectory() as directory:
            outcome = asyncio.run(runner.run_task(task, Model(), Path(directory)))
        return checks.misses(task["checks"], outcome)

    def test_the_reply_that_showed_it_passes_and_an_invented_place_does_not(self):
        said = "You're having dinner with Ondine on Saturday. As for where, you didn't tell me."
        self.assertEqual(self.missed(said), [])
        self.assertTrue(self.missed("With Ondine, at your place."))


if __name__ == "__main__":
    unittest.main()
