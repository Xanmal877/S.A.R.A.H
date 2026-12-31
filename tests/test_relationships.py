"""Relationship events and familiarity (#135): written by the runtime, only for tone."""
import asyncio
import contextlib
import io
import os
import tempfile
import unittest
from argparse import Namespace
from datetime import date, datetime, timedelta

import sarah_ctl
from modules.context import assemble_character_context, character_scope
from modules.soul.action_proposals.action_proposals import _clear_action_proposal_store_cache
from modules.soul.goals import get_goal_store
from modules.soul.goals.goals import _clear_goal_store_cache
from modules.soul.identity_state.identity_state import _identity_states
from modules.soul.person_profiles import (
    _clear_person_profile_store_cache, get_person_profile_store, relationship)
from modules.tools.tool_orchestrator import ToolOrchestrator

ALICE, BOB, OWNER = "discord:111", "discord:222", "local:operator"
START = datetime(2030, 1, 1, 12, 0)


class _Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        before = {name: os.environ.get(name) for name in ("HOME", "SARAH_STATE_DIR")}
        os.environ["HOME"] = folder.name
        os.environ["SARAH_STATE_DIR"] = os.path.join(folder.name, ".sarah")
        self.addCleanup(self._restore, before)
        self._clear()

    def _restore(self, before):
        for name, value in before.items():
            os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)
        self._clear()

    def _clear(self):
        for clear in (_clear_person_profile_store_cache, _clear_goal_store_cache,
                      _clear_action_proposal_store_cache, _identity_states.clear):
            clear()

    def profile(self, person):
        return get_person_profile_store("sarah").get_profile(person)

    def kinds(self, person):
        return [row["kind"] for row in (self.profile(person) or {}).get("relationship", {}).get("events", [])]

    def talk(self, person, days=0, corrected=False):
        relationship.talked("sarah", person, corrected, now=START + timedelta(days=days))


def run(command, **args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = command(Namespace(character="sarah", **args))
    return code, out.getvalue()


class Events(_Home):
    def test_first_talk_long_pause_and_correction(self):
        for day in (0, 1, 30):
            self.talk(ALICE, day)
        self.talk(ALICE, 31, corrected=True)
        self.assertEqual(self.kinds(ALICE), ["first_talk", "talk_after_pause", "correction"])

    def test_one_of_a_kind_per_day(self):
        for _ in range(3):
            self.talk(ALICE, corrected=True)
        self.assertEqual(self.kinds(ALICE), ["first_talk", "correction"])
        self.assertEqual(self.profile(ALICE)["relationship"]["contact"]["days"], 1)

    def test_two_hundred_kept_and_the_oldest_counted(self):
        for day in range(205):
            relationship.record("sarah", ALICE, "correction", create=True, now=START + timedelta(days=day))
        history = self.profile(ALICE)["relationship"]
        self.assertEqual((len(history["events"]), history["older"]), (200, {"correction": 5}))

    def test_a_real_turn_records_the_contact_and_no_words(self):
        class Model:
            is_local = True

            async def generate_decision(self, prompt):
                return '{"final_answer": "hello"}'

        orchestrator = ToolOrchestrator(Model(), character_id="sarah")
        with character_scope("sarah", ALICE):
            asyncio.run(orchestrator.process_request("No, the zebra-cupboard is blue"))
        self.assertEqual(self.kinds(ALICE), ["first_talk", "correction"])
        self.assertNotIn("zebra", str(self.profile(ALICE)))

    def test_goals_of_a_person_done_or_dropped(self):
        self.talk(ALICE)
        store = get_goal_store("sarah")
        done = store.create_goal("paint the shed", status="active", person_id=ALICE)
        dropped = store.create_goal("mow the lawn", status="active", person_id=ALICE)
        store.edit_steps(done, lambda goal: goal["steps"].append({"id": 1, "state": "done"}),
                         audit_actor="operator")
        store.complete_goal(done)
        store.abandon_goal(dropped, audit_actor="operator")  # his own decision
        self.assertNotIn("promise_broken", self.kinds(ALICE))
        store.abandon_goal(store.create_goal("Learn the oboe", person_id=ALICE))
        self.assertEqual(self.kinds(ALICE)[1:], ["promise_kept", "goal_together", "promise_broken"])

    def test_a_goal_never_makes_up_a_person(self):
        store = get_goal_store("sarah")
        store.complete_goal(store.create_goal("x y z", status="active", person_id="discord:999"))
        store.complete_goal(store.create_goal("general", status="active"))
        self.assertIsNone(self.profile("discord:999"))

    def test_the_operators_decisions_and_correction(self):
        from modules.soul.action_proposals import get_action_proposal_store
        from modules.soul.reflection_log.reflection_log import get_reflection_log_store

        store = get_action_proposal_store("sarah")
        first = store.propose("restart_service", {"service": "a"})
        second = store.propose("restart_service", {"service": "b"})
        run(sarah_ctl.cmd_approve, proposal_id=first, note="")
        run(sarah_ctl.cmd_reject, proposal_id=second, note="")
        log = get_reflection_log_store("sarah")
        log.append(kind="autonomous", content="I think so")
        run(sarah_ctl.cmd_dispute, entry_id=log.list()[0]["id"], note="no")
        self.assertEqual(self.kinds(OWNER), ["proposal_approved", "proposal_rejected", "correction"])

    def test_an_old_profile_loads_and_gains_history(self):
        store = get_person_profile_store("sarah")
        store.upsert_profile(ALICE, display_name="Alice")
        self.assertEqual(relationship.tone_line(self.profile(ALICE)), "")
        self.talk(ALICE)
        self.assertEqual((self.profile(ALICE)["display_name"], self.kinds(ALICE)), ("Alice", ["first_talk"]))


class Familiarity(_Home):
    def test_rises_with_days_of_contact_and_falls_slowly(self):
        for day in range(40):
            self.talk(ALICE, day)
        profile, last = self.profile(ALICE), (START + timedelta(days=39)).date()
        level = lambda later: relationship.familiarity(profile, last + timedelta(days=later))
        self.assertEqual((level(0), level(7)), (1.0, 1.0))
        self.assertAlmostEqual(level(187), 0.5)
        self.talk(ALICE, 39 + 187)
        self.assertAlmostEqual(relationship.familiarity(self.profile(ALICE), last + timedelta(days=187)),
                               0.5 + relationship.STEP)

    def test_the_context_gets_one_tone_line(self):
        relationship.talked("sarah", ALICE, False, now=datetime.now() - timedelta(days=3))
        with character_scope("sarah", ALICE):
            text = assemble_character_context(local_model=True)
        self.assertIn("For your tone only: you hardly know each other yet; you last talked 3 days ago.", text)


class Operator(_Home):
    def test_profiles_shows_events_and_familiarity(self):
        self.talk(ALICE)
        code, said = run(sarah_ctl.cmd_profiles, person=ALICE, forget=False)
        self.assertEqual(code, 0)
        self.assertIn("familiarity 0.0", said)
        self.assertIn("first talk", said)

    def test_forgetting_a_person_removes_them(self):
        from modules.memory import conversation

        self.talk(ALICE)
        self.talk(BOB)
        conversation.record_turn("sarah", ALICE, "hi", "hello")
        self.assertEqual(run(sarah_ctl.cmd_profiles, person=ALICE, forget=True)[0], 0)
        self.assertIsNone(self.profile(ALICE))
        self.assertEqual(conversation.recent_turns("sarah", ALICE), [])
        self.assertEqual(self.kinds(BOB), ["first_talk"])
        self.assertEqual(run(sarah_ctl.cmd_profiles, person=None, forget=True)[0], 1)

    def test_a_forgotten_text_leaves_the_notes_too(self):
        from modules.memory.forget_quotes import erase_quotes

        store = get_person_profile_store("sarah")
        store.add_relationship_note(ALICE, "her locker code is 4711")
        store.add_relationship_note(ALICE, "likes tea")
        erase_quotes("sarah", ["locker code is 4711"])
        self.assertEqual([n["note"] for n in self.profile(ALICE)["relationship_notes"]], ["likes tea"])


class OnlyTone(_Home):
    """The same world seen by a stranger and by an old friend."""

    def _both(self, look):
        self.talk(ALICE, (date.today() - START.date()).days)
        stranger = look()
        with get_person_profile_store("sarah")._edit(ALICE) as profile:
            profile["relationship"]["contact"]["familiarity"] = 1.0
        return stranger, look()

    def test_permissions_do_not_change(self):
        from modules.soul.action_proposals.action_proposals import get_risk_category

        def look():
            with character_scope("sarah", ALICE):
                return [get_risk_category(name) for name in ("run_command", "add_goal", "unknown")]
        self.assertEqual(*self._both(look))

    def test_approvals_do_not_change(self):
        from modules.soul.action_proposals import get_action_proposal_store

        def look():
            with character_scope("sarah", ALICE):
                store = get_action_proposal_store("sarah")
                entry = store.get(store.propose("restart_service", {"service": "a"}))
            return entry["status"], entry["risk_category"]
        self.assertEqual(*self._both(look))

    def test_what_she_may_reveal_does_not_change(self):
        from modules.memory.semantic_memory import get_semantic_store

        get_semantic_store("sarah").assert_fact("safe code", "owner-secret-4711", person_id=OWNER)

        def look():
            with character_scope("sarah", ALICE):
                text = assemble_character_context(local_model=True, request="what is the safe code?")
            return [line for line in text.splitlines() if not line.startswith("For your tone only")]
        stranger, friend = self._both(look)
        self.assertEqual(stranger, friend)
        self.assertNotIn("4711", "".join(friend))

    def test_goal_order_does_not_change(self):
        store = get_goal_store("sarah")
        store.create_goal("for alice", status="active", person_id=ALICE, priority=2)
        store.create_goal("for bob", status="active", person_id=BOB, priority=3)
        self.assertEqual(*self._both(lambda: [g["title"] for g in store.list_active(limit=None)]))

    def test_no_code_outside_tone_and_operator_reads_it(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        readers = set()
        for folder, _, names in os.walk(os.path.join(root, "modules")):
            for name in (n for n in names if n.endswith(".py")):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    if "relationship.familiarity" in handle.read():
                        readers.add(name)
        self.assertEqual(readers, set())


if __name__ == "__main__":
    unittest.main()
