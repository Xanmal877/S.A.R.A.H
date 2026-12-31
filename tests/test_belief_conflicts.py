"""Her inference never replaces a fact the user stated or a tool showed (#85)."""
import ast
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.context import assemble_character_context, character_scope
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.memory.semantic_tools import add_semantic_fact, consolidate_episode, retrieve_facts
from modules.soul.identity_state.identity_state import _clear_identity_state_cache

ROOT = Path(__file__).resolve().parents[1]
FUTURE = "9999-01-01T00:00:00"


class Beliefs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": temp.name})
        env.start()
        self.addCleanup(env.stop)
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        self.enterContext(character_scope("sarah", None))
        self.store = get_semantic_store("sarah")

    def add(self, value, kind="inferred", **kwargs):
        return self.store.add_fact("city", value, source_kind=kind, keep_stated=True, **kwargs)

    def status(self, fact_id):
        fact = self.store.get_fact(fact_id)
        return fact["status"] if fact else "forgotten"

    def context(self, request=None):
        with character_scope("sarah", None):
            return assemble_character_context(None, request=request)

    def test_inference_stands_beside_a_stated_or_observed_fact(self):
        for stated in ("user_stated", "tool_evidence"):
            for guess in ("inferred", "generated"):
                with self.subTest(stated=stated, guess=guess):
                    person = f"{stated}-{guess}"
                    fact = self.add("Mesa", stated, person_id=person)
                    held = self.add("Tempe", guess, person_id=person)
                    self.assertEqual((self.status(fact), self.status(held)), ("active", "hypothesis"))
                    self.assertEqual([f["value"] for f in self.store.retrieve(person_id=person)], ["Mesa"])

    def test_newer_hypothesis_replaces_older_and_a_statement_replaces_both(self):
        fact = self.add("Mesa", "user_stated")
        first = self.add("Tempe")
        self.assertEqual(self.add("Tempe"), first)
        second = self.add("Yuma")
        self.assertEqual((self.status(first), self.status(second)), ("superseded", "hypothesis"))
        newer = self.add("Ajo", "tool_evidence")
        self.assertEqual([self.status(i) for i in (fact, second, newer)],
                         ["superseded", "superseded", "active"])

    def test_restating_the_fact_drops_the_hypothesis(self):
        fact = self.add("Mesa", "user_stated")
        held = self.add("Tempe")
        self.assertEqual(self.add("Mesa", "user_stated"), fact)
        self.assertEqual(self.status(held), "superseded")

    def test_same_value_inference_writes_nothing(self):
        fact = self.add("Mesa", "user_stated")
        self.assertEqual(self.add("Mesa"), fact)
        self.assertEqual((self.store.count(), self.store.get_fact(fact)["source_kind"]), (1, "user_stated"))

    def test_legacy_unknown_facts_are_not_protected(self):
        fact = self.add("Mesa")
        with contextlib.closing(self.store._connect()) as conn, conn:
            conn.execute("UPDATE facts SET source_kind=NULL")
        self.assertEqual(self.status(self.add("Tempe")), "active")
        self.assertEqual(self.status(fact), "superseded")

    def test_rendering_and_retraction(self):
        fact = self.add("Mesa", "user_stated")
        held = self.add("Tempe")
        for request in (None, "Mesa", "Tempe"):
            with self.subTest(request=request):
                self.assertIn("Mesa - user said - confidence 0.50\n  you also inferred: Tempe (unconfirmed)",
                              self.context(request))
        self.assertIn("you also inferred: Tempe (unconfirmed)", retrieve_facts(query="Tempe"))
        self.store.retract_fact(fact, "wrong", "operator")
        self.assertEqual(self.status(held), "hypothesis")
        self.assertEqual(self.store.retrieve(), [])
        self.assertIn("[city] Tempe - I inferred - confidence 0.50 - unconfirmed", self.context("city"))
        self.assertNotIn("Mesa", self.context("city"))

    def test_every_model_write_keeps_stated_facts(self):
        writes = [call for path in (ROOT / "modules").rglob("*.py") if path.name != "semantic_memory.py"
                  for call in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                  if isinstance(call, ast.Call) and getattr(call.func, "attr", "") in ("assert_fact", "add_fact")]
        self.assertEqual(len(writes), 2)
        for call in writes:
            self.assertIn("keep_stated=True", ast.unparse(call))

    def test_automatic_retention_leaves_an_orphaned_hypothesis(self):
        fact = self.add("Mesa", "user_stated")
        held = self.add("Tempe")
        self.store.retract_fact(fact, "wrong", "operator")
        self.assertEqual(self.store.forget_old_revisions(FUTURE, "old", orphans=False), 1)
        self.assertEqual((self.status(fact), self.status(held)), ("forgotten", "hypothesis"))

    def test_tools_say_the_stated_fact_stands(self):
        self.add("Mesa", "user_stated")
        episode = get_episodic_store("sarah").record("conversation", "talked", source="cli")
        for result in (add_semantic_fact("city", "Tempe"), consolidate_episode(episode, "city", "Yuma")):
            self.assertIn("The stated fact stands", result)
            self.assertIn("unconfirmed hypothesis", result)

    def run_ctl(self, *argv):
        out = io.StringIO()
        with patch("sys.argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(out):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def test_operator_sees_and_forgets_hypotheses(self):
        fact = self.add("Mesa", "user_stated")
        held = self.add("Tempe", source_episode_id=7)
        self.assertIn(f"#{held}  hypothesis", self.run_ctl("facts", "--history")[1])
        self.assertEqual(self.store.forget_old_revisions(FUTURE, "old"), 0)
        self.store.retract_fact(fact, "wrong", "operator")
        self.assertEqual(self.store.forget_old_revisions(FUTURE, "old"), 2)
        self.assertEqual(self.status(held), "forgotten")

    def test_every_forget_command_reaches_a_hypothesis(self):
        for name, forget in (("fact", lambda i: self.store.forget_fact(i, "r")),
                             ("topic", lambda i: self.store.forget_fact(i - 1, "r", whole_topic=True)),
                             ("episode", lambda i: self.store.forget_episode_facts(7, "r"))):
            with self.subTest(name=name):
                self.add("Mesa", "user_stated", person_id=name)
                held = self.add("Tempe", person_id=name, source_episode_id=7)
                forget(held)
                self.assertEqual(self.status(held), "forgotten")


if __name__ == "__main__":
    unittest.main()
