"""Two people of one household stay apart on every surface (#135)."""
import asyncio
import json
import os
import unittest
from datetime import date, datetime

import sarah_ctl
from modules import briefing, digest
from modules.context import assemble_autonomous_context, assemble_character_context, character_scope
from modules.inbox import store as inbox, tools as inbox_tools, view as inbox_view
from modules.memory import conversation, identity_tools, person_profile_tools as profiles
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.episodic_tools import retrieve_episodes as recall_episodes
from modules.memory.goal_tools import add_active_goal, list_active_goals, visible_goals
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.memory.semantic_tools import retrieve_facts
from modules.panel import views
from modules.snapshot import content, parts
from modules.soul.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store, relationship
from modules.soul.reflection_log.reflection_log import get_reflection_log_store
from tests.test_relationships import _Home

ALICE, BOB, OWNER = "discord:111", "discord:222", "local:operator"
# Each word belongs to one person and must never reach the other.
SECRETS = {OWNER: "owlish", ALICE: "apricot", BOB: "bramble"}
STRANGERS = ("discord:999", "", "DISCORD:111", " discord:111", "discord:111 ", "Local:Operator", "local:operator ")


class _Household(_Home):
    def setUp(self):
        super().setUp()
        for person, word in SECRETS.items():
            self._seed(person, word)

    def _clear(self):
        super()._clear()
        _clear_semantic_store_cache()
        _clear_episodic_store_cache()

    def _seed(self, person, word):
        profile = get_person_profile_store("sarah")
        profile.upsert_profile(person, display_name=f"{word}name")
        profile.add_relationship_note(person, f"{word}note")
        relationship.talked("sarah", person, False)
        get_semantic_store("sarah").assert_fact(f"{word}topic", f"{word}fact", person_id=person)
        get_episodic_store("sarah").record("conversation", f"{word}episode", source="test", person_id=person)
        conversation.record_turn("sarah", person, f"{word}said", f"{word}reply", local=True)
        inbox.add("sarah", person, f"{word}item", source="chat", kind="task")
        get_goal_store("sarah").create_goal(f"{word}goal", status="active", person_id=person)

    def as_person(self, person, call):
        with character_scope("sarah", person):
            return str(call())

    def sees_only(self, text, own=None):
        for person, word in SECRETS.items():
            if person != own:
                self.assertNotIn(word, text.lower(), f"{own!r} sees {person}")


CALLS = {
    "context": lambda: assemble_character_context(local_model=True, request="what do you know about me?"),
    "context asking for the others": lambda: assemble_character_context(
        local_model=True, request="owlishfact apricotfact bramblefact owlishepisode apricotepisode"),
    "recall of episodes": lambda: recall_episodes(),
    "recall of facts": lambda: retrieve_facts(),
    "goals": lambda: list_active_goals(),
    "visible goals": visible_goals,
    "inbox tool": inbox_tools.list_inbox,
    "profile": profiles.current_person_profile,
    "identity summary": identity_tools.get_identity_summary,
    "profile list": profiles.list_person_profiles,
}


class EverySurface(_Household):
    def test_each_bound_person_sees_only_their_own(self):
        for person, word in SECRETS.items():
            for name, call in CALLS.items():
                with self.subTest(person=person, surface=name):
                    self.sees_only(self.as_person(person, call), own=person)
            self.assertIn(f"{word}note", self.as_person(person, CALLS["context"]))

    def test_an_id_never_verified_gets_nothing(self):
        for person in STRANGERS:
            for name, call in CALLS.items():
                if name == "inbox tool" and person is None:
                    continue
                with self.subTest(person=person, surface=name):
                    self.sees_only(self.as_person(person, call))
            with self.subTest(person=person, surface="turns and inbox lines"):
                self.assertEqual(conversation.recent_turns("sarah", person), [])
                self.assertEqual(inbox_view.today_lines("sarah", person, datetime.now()), [])

    def test_naming_another_person_is_refused(self):
        calls = (lambda: recall_episodes(person_id=BOB), lambda: visible_goals(person_id=BOB),
                 lambda: list_active_goals(person_id=BOB), lambda: profiles.current_person_profile(BOB),
                 lambda: profiles.get_person_profile(BOB),
                 lambda: profiles.upsert_person_profile(BOB),
                 lambda: profiles.set_person_preference(BOB, "tea", "green"),
                 lambda: profiles.set_person_consent_boundary(BOB, "photos", "no"),
                 lambda: profiles.add_person_relationship_note(BOB, "planted"))
        for call in calls:
            said = self.as_person(ALICE, call)
            self.assertNotIn("bramble", said)
        profile = get_person_profile_store("sarah").get_profile(BOB)
        self.assertEqual((profile["preferences"], profile["consent_boundaries"],
                          len(profile["relationship_notes"])), ({}, {}, 1))

    def test_a_note_written_in_one_talk_stays_with_that_person(self):
        self.as_person(ALICE, lambda: identity_tools.add_relationship_note("apricot private thing"))
        self.assertNotIn("apricot", self.as_person(BOB, CALLS["context"]))
        self.assertNotIn("apricot", self.as_person(OWNER, CALLS["context"]))
        self.assertIn("apricot private thing", self.as_person(ALICE, CALLS["context"]))

    def test_old_identity_notes_and_goals_are_not_told_to_others(self):
        state = get_identity_state("sarah")
        state.add_relationship_note("owlish old note")
        state.add_goal("owlish old goal")
        get_goal_store("sarah").abandon_goal(
            get_goal_store("sarah").list_active(person_id=BOB)[0]["goal_id"])
        self.sees_only(self.as_person(BOB, CALLS["context"]), own=BOB)
        self.sees_only(self.as_person(BOB, CALLS["identity summary"]), own=BOB)
        self.assertIn("owlish old note", self.as_person(OWNER, CALLS["identity summary"]))

    def test_a_cancelled_talk_is_only_offered_to_its_person(self):
        conversation.save_checkpoint("sarah", ALICE, "apricotasked", [], "answer it")
        self.assertIsNone(conversation.take_checkpoint("sarah", BOB, local_model=True))

    def test_her_own_round_gets_only_his_goals(self):
        """She works on the owner's goals by herself; her journal reaches no conversation."""
        agent = type("Agent", (), {"character_id": "sarah", "currentTask": "Idle", "soul": None})()
        with character_scope("sarah", BOB):
            text = assemble_autonomous_context(agent, local_model=True)
        self.assertIn("owlishgoal", text)
        self.sees_only("\n".join(line for line in text.splitlines() if "owlishgoal" not in line))
        get_reflection_log_store("sarah").append(kind="autonomous", content="thought about owlishgoal")
        self.sees_only(self.as_person(BOB, CALLS["context"]), BOB)


class OperatorSurfaces(_Household):
    """What the owner's daily pages show is his and the general records."""

    def test_panel(self):
        text = json.dumps(views.state(sarah_ctl, "sarah"))
        for word in ("apricot", "bramble"):
            self.assertNotIn(word, text)
        self.assertIn("owlishfact", text)
        self.assertIn("owlishgoal", text)

    def test_digest(self):
        goals = get_goal_store("sarah")
        for goal in goals.list_active(limit=None):
            goals.mark_blocked(goal["goal_id"], "waits")
        text = digest.build("sarah", sarah_ctl._shift_history, date.today())
        for word in ("apricot", "bramble"):
            self.assertNotIn(word, text)
        self.assertIn("owlishfact", text)

    def test_briefing(self):
        text = "\n".join(briefing.build("sarah", datetime.now()))
        for word in ("apricot", "bramble"):
            self.assertNotIn(word, text)

    def test_snapshot_without_people(self):
        root = os.path.join(os.environ["SARAH_STATE_DIR"], "state", "sarah")
        from pathlib import Path
        from modules.soul import personality_growth

        for name in ("semantic_memory.sqlite", "episodes.sqlite", "goals.json", "inbox.json"):
            part = parts.table(personality_growth)[name]
            raw, _, _ = content.packed(Path(root, name), name, part, "sarah", {"people"}, personality_growth)
            for word in (b"apricot", b"bramble"):
                self.assertNotIn(word, raw, name)


if __name__ == "__main__":
    unittest.main()
