"""Guards for a large state (#119). They count work, not time."""
import asyncio
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

from agents import baseAgent
from agents.sarah import SarahAgent
from modules.memory import episodic_memory, recall, semantic_memory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import make_big_state  # noqa: E402


class _Isolated(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "state-root"
        patched = mock.patch.dict(os.environ, {"SARAH_STATE_DIR": str(self.root),
                                               "SARAH_AUTONOMOUS_ROUNDS_PER_HOUR": "0"})
        patched.start()
        self.addCleanup(patched.stop)


class Generator(_Isolated):
    def test_refuses_the_real_root_and_a_used_folder(self):
        real = Path("~/.sarah").expanduser()
        with mock.patch.object(make_big_state.pwd, "getpwuid") as user:
            user.return_value.pw_dir = str(real.parent)
            for wanted in (real, real / "inside", real.parent):
                self.assertRaises(SystemExit, make_big_state.refuse, wanted.resolve())
        self.root.mkdir()
        (self.root / "something").write_text("kept")
        self.assertRaises(SystemExit, make_big_state.build, self.root, 0)
        self.assertEqual([p.name for p in self.root.iterdir()], ["something"])

    def test_the_small_state_loads(self):
        from modules import audit_log, restore_drill

        make_big_state.build(self.root, 0)
        self.assertIsNone(audit_log.verify(self.root)[0])
        with mock.patch("builtins.print") as printed:
            self.assertEqual(restore_drill.main(), 0, printed.call_args_list)


class FactLookup(_Isolated):
    def test_the_hypothesis_lookup_uses_the_topic_index(self):
        store = semantic_memory.SemanticMemoryStore("sarah")
        for number in range(30):
            store.assert_fact(f"boat {number}", "blue")
        asked = []
        with mock.patch.object(semantic_memory, "read_rows",
                               lambda path, sql, params, **kw: asked.append((sql, params)) or []):
            store.retrieve(terms=recall.terms("boat"), hypotheses=True)
        conn = sqlite3.connect(store.storage_path)
        self.addCleanup(conn.close)
        plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + asked[0][0], asked[0][1])]
        inner = [line for line in plan if line.startswith("SEARCH m ")]
        self.assertEqual(len(inner), 1, plan)
        self.assertIn("idx_facts_char_topic (character_id=? AND topic=?)", inner[0])

    def test_a_hypothesis_still_brings_its_fact(self):
        store = semantic_memory.SemanticMemoryStore("sarah")
        store.assert_fact("tea", "green", source_kind="user_stated")
        store.assert_fact("tea", "a heron", keep_stated=True)
        found = store.retrieve(terms=recall.terms("heron"), hypotheses=True)
        self.assertEqual([(f["value"], f["hypothesis"]) for f in found], [("green", "a heron")])


class EpisodeLookup(_Isolated):
    def test_a_search_by_words_does_not_read_in_salience_order(self):
        store = episodic_memory.EpisodicMemoryStore("sarah")
        store.record("task", "the boat", salience=0.1)
        store.record("task", "a boat", salience=0.9)
        asked = []

        def read(path, sql, params, **kw):
            asked.append(sql)
            return real(path, sql, params, **kw)

        real = episodic_memory.read_rows
        with mock.patch.object(episodic_memory, "read_rows", read):
            found = store.retrieve(terms=recall.terms("boat"))
        self.assertEqual([episode["content"] for episode in found], ["a boat", "the boat"])
        self.assertNotIn("ORDER BY", asked[0])


class Ranking(unittest.TestCase):
    def test_each_distinct_word_is_matched_once(self):
        records = [{"id": number, "text": "cats gardening boat lamp"} for number in range(200)]
        records.append({"id": 200, "text": "nothing here"})
        with mock.patch.object(recall, "_same_word", wraps=recall._same_word) as compared:
            ranked = recall.rank(records, ["cat", "garden"], lambda record: record["text"])
        self.assertEqual([record["id"] for record in ranked], list(range(199, -1, -1)))
        self.assertLessEqual(compared.call_count, 2 * 6)


class AtRest(_Isolated):
    def test_a_tick_at_rest_writes_nothing(self):
        def files():
            return {str(p): p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()}

        seen, ticks, real_sleep = [], [], asyncio.sleep

        async def sleep(seconds):
            ticks.append(seconds)
            if len(ticks) == 1:
                await real_sleep(0.5)  # what the first tick started in the background
                seen.append(files())
            if len(ticks) == 20:
                seen.append(files())
                raise asyncio.CancelledError

        agent = SarahAgent()
        agent.watchdog = mock.Mock()
        health = mock.Mock(status={})
        with mock.patch.object(baseAgent.asyncio, "sleep", sleep), \
                self.assertRaises(asyncio.CancelledError):
            asyncio.run(baseAgent._tick_loop(agent, health))
        self.assertEqual(len(ticks), 20)
        self.assertEqual(seen[0], seen[1])


if __name__ == "__main__":
    unittest.main()
