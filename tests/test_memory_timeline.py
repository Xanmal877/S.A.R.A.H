"""Memory by date, contradictions the operator settles, and which equal match comes first (#98)."""
import contextlib
import io
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

import sarah_ctl
from modules.context import assemble_character_context, character_scope
from modules.memory import recall
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.episodic_tools import retrieve_episodes
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.identity_state.identity_state import _clear_identity_state_cache
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry

ALICE, BOB = "discord:1", "discord:2"
TODAY = date(2026, 12, 30)  # a Wednesday


def ago(days):
    return (datetime.now() - timedelta(days=days)).replace(hour=12).isoformat()


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": temp.name})
        env.start()
        self.addCleanup(env.stop)
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        self.facts = get_semantic_store("sarah")
        self.episodes = get_episodic_store("sarah")

    def note(self, content, days=0, person=ALICE, **fields):
        fields.setdefault("recorded_at", ago(days))
        return self.episodes.record(fields.pop("kind", "note"), content, person_id=person, **fields)

    def memories(self, request):
        with character_scope("sarah", ALICE):
            context = assemble_character_context(None, request=request)
        return context.split("\n[RELEVANT MEMORIES]", 1)[1].split("\n\n", 1)[0].split("\n")[1:]

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()


class ConversationByDate(Case):
    def setUp(self):
        super().setUp()
        for number in range(8):
            self.note(f"old triumph {number}", days=40, salience=1.0)

    def test_yesterday_brings_yesterday_and_nothing_else(self):
        self.note("fixed the fence", days=1, salience=0.1)
        self.note("bob painted", days=1, person=BOB)
        self.note("today's soup", days=0)
        lines = self.memories("what did we do yesterday?")
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("fixed the fence", lines[0])

    def test_an_empty_period_is_said_and_nothing_unrelated_fills_it(self):
        self.note("bob only", days=1, person=BOB)
        self.assertEqual(self.memories("what did we do yesterday?"), ["no memories from that period"])

    def test_words_match_first_inside_the_period(self):
        self.note("loud day", days=1, salience=0.9)
        self.note("mended the gate", days=1, salience=0.1)
        lines = self.memories("what did we do to the gate yesterday?")
        self.assertIn("mended the gate", lines[0])
        self.assertIn("loud day", lines[1])
        self.assertEqual(len(lines), 2)

    def test_no_period_keeps_the_general_records(self):
        self.note("fixed the fence", days=1, salience=0.1)
        self.assertIn("old triumph", "\n".join(self.memories("how is the fence?")))


class Periods(unittest.TestCase):
    def test_named_periods(self):
        spans = {
            "what did we do today": (TODAY, TODAY),
            "yesterday": (date(2026, 12, 29),) * 2,
            "3 days ago": (date(2026, 12, 27),) * 2,
            "two days ago": (date(2026, 12, 28),) * 2,
            "last week": (date(2026, 12, 21), date(2026, 12, 27)),
            "what did I fix this week": (date(2026, 12, 28), TODAY),
            "what happened on monday": (date(2026, 12, 28),) * 2,
            "what did we do on wednesday": (date(2026, 12, 23),) * 2,
            "what did we do in october": (date(2026, 10, 1), date(2026, 10, 31)),
            "what did we do in may?": (date(2026, 5, 1), date(2026, 5, 31)),
            "what was said in december 2025": (date(2025, 12, 1), date(2025, 12, 31)),
            "2026-10-05": (date(2026, 10, 5),) * 2,
        }
        for text, span in spans.items():
            with self.subTest(text=text):
                self.assertEqual(recall.period(text, TODAY), span)

    def test_ordinary_or_ambiguous_words_are_no_date(self):
        for text in ("I may go", "we march at dawn", "did you sit in the sun", "what is in may contain",
                     "what's the weather today", "remind me on monday", "we fly in october",
                     "yesterday or last week?", "my passport expires 2027-01-01", "2026-13-45",
                     "what did we discuss on sun"):
            with self.subTest(text=text):
                self.assertIsNone(recall.period(text, TODAY))


class Filters(Case):
    def setUp(self):
        super().setUp()
        self.old = self.note("alpha", recorded_at="2026-10-05T23:59:59.999999", kind="task", goal_id="g1")
        self.new = self.note("beta", recorded_at="2026-10-06T00:00:00")
        self.bob = self.note("gamma", recorded_at="2026-10-05T08:00:00", person=BOB)

    def ids(self, **filters):
        return sorted(e["id"] for e in self.episodes.retrieve(**filters))

    def test_store_days_are_inclusive(self):
        day = "2026-10-05"
        self.assertEqual(self.ids(since=day, until=day), sorted([self.old, self.bob]))
        self.assertEqual(self.ids(since="2026-10-06"), [self.new])
        self.assertEqual(self.ids(goal_id="g1"), [self.old])
        self.assertEqual(self.ids(about=BOB), [self.bob])
        with self.assertRaises(ValueError):
            self.ids(since="last tuesday")

    def test_operator_filters(self):
        code, out = self.ctl("episodes", "--since", "2026-10-05", "--until", "2026-10-05",
                             "--kind", "task", "--goal", "g1", "--person", ALICE)
        self.assertEqual(code, 0)
        self.assertIn("alpha", out)
        self.assertNotIn("beta", out)
        self.assertNotIn("gamma", self.ctl("episodes", "--person", ALICE)[1])
        self.assertEqual(self.ctl("episodes", "--since", "soon")[0], 1)

    def test_tool_filters_stay_with_the_caller(self):
        with character_scope("sarah", ALICE):
            found = retrieve_episodes(since="2026-10-05", until="2026-10-05")
            self.assertIn("alpha", found)
            self.assertNotIn("beta", found)
            self.assertNotIn("gamma", found)
            self.assertNotIn("beta", retrieve_episodes(goal_id="g1"))
            self.assertIn("Refused", retrieve_episodes(person_id=BOB, since="2026-10-05"))
            self.assertIn("YYYY-MM-DD", retrieve_episodes(since="soon"))


class Contradictions(Case):
    def setUp(self):
        super().setUp()
        self.stated = self.facts.add_fact("city", "Mesa", source_kind="user_stated", person_id=ALICE,
                                          confidence=0.9)
        self.held = self.facts.add_fact("city", "Tempe", person_id=ALICE, keep_stated=True)
        self.facts.add_fact("tea", "green", source_kind="user_stated")

    def statuses(self):
        return [self.facts.get_fact(i)["status"] for i in (self.stated, self.held)]

    def settle(self, keep, fact_id=None, reason="checked"):
        return self.ctl("contradictions", "settle", str(fact_id or self.stated),
                        "--keep", keep, "--reason", reason)

    def test_listing_shows_both_sides_with_source_confidence_and_date(self):
        code, out = self.ctl("contradictions")
        self.assertEqual(code, 0)
        today = date.today().isoformat()
        self.assertRegex(out, rf'"Mesa"  user_stated  0\.90  {today}')
        self.assertRegex(out, rf'"Tempe"  inferred  0\.50  {today}')
        self.assertNotIn("green", out)

    def test_either_side_becomes_the_stated_fact_and_history_stays(self):
        for keep, value in (("stated", "Mesa"), ("inferred", "Tempe")):
            with self.subTest(keep=keep):
                self.assertEqual(self.settle(keep)[0], 0)
                [fact] = self.facts.retrieve(person_id=ALICE, topic="city", hypotheses=True)
                self.assertEqual((fact["value"], fact["source_kind"], fact["status"]),
                                 (value, "user_stated", "active"))
                self.assertEqual(fact["metadata"]["settled"]["by"], "operator")
                self.assertEqual(fact["metadata"]["settled"]["reason"], "checked")
                self.assertEqual(self.statuses(), ["superseded", "superseded"])
                self.assertIn("No contradictions.", self.ctl("contradictions")[1])
            self.setUp()

    def test_nothing_changes_without_a_reason_or_a_contradiction(self):
        self.assertEqual(self.settle("stated", reason="  ")[0], 1)
        self.assertEqual(self.settle("stated", fact_id=self.held)[0], 1)
        self.assertEqual(self.settle("stated", fact_id=999)[0], 1)
        self.assertEqual(self.statuses(), ["active", "hypothesis"])

    def test_no_tool_settles_one(self):
        register_all_tools()
        self.assertEqual([name for name in registry._tools if "contradiction" in name or "settle" in name], [])


class Order(Case):
    def values(self, text):
        return [f["value"] for f in self.facts.retrieve(terms=recall.terms(text))]

    def test_stated_and_shown_facts_precede_equal_inferences(self):
        for topic, kind, salience in (("a", "inferred", 0.9), ("b", "user_stated", 0.1),
                                      ("c", "tool_evidence", 0.2)):
            self.facts.add_fact(topic, f"boiler {topic}", source_kind=kind, salience=salience)
        self.assertEqual(self.values("boiler"), ["boiler c", "boiler b", "boiler a"])

    def test_a_better_match_still_beats_a_stated_one(self):
        self.facts.add_fact("a", "boiler service", salience=0.1)
        self.facts.add_fact("b", "boiler", source_kind="user_stated")
        self.assertEqual(self.values("boiler service")[0], "boiler service")

    def test_newer_before_older_on_one_topic_only(self):
        self.facts.add_fact("boiler", "old", salience=0.9, person_id=ALICE, created_at="2026-01-01")
        self.facts.add_fact("boiler", "new", salience=0.1, created_at="2026-02-01")
        self.facts.add_fact("other", "boiler elsewhere", salience=0.5, created_at="2026-03-01")
        self.assertEqual(self.values("boiler"), ["new", "old", "boiler elsewhere"])


if __name__ == "__main__":
    unittest.main()
