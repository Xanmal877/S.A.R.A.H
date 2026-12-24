import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.context import _memory_reminder_summary, _semantic_fact_summary
from modules.memory.episodic_memory import (
    _clear_episodic_store_cache,
    episodic_memory_summary,
    get_episodic_store,
)
from modules.memory.semantic_memory import (
    _clear_semantic_store_cache,
    get_semantic_store,
    render_facts,
    semantic_fact_summary,
)
from modules.soul.identity_state import get_identity_state
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry
import sarah_ctl

try:
    import sarah_soul_mcp
except ImportError:
    sarah_soul_mcp = None

CTL = Path(__file__).resolve().parents[1] / "sarah_ctl.py"


class _StateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, SARAH_STATE_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        for clear in (_clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        for var, value in ((active_character_id, "sarah"), (active_person_id, None)):
            self.addCleanup(var.reset, var.set(value))
        self.facts = get_semantic_store("sarah")
        self.episodes = get_episodic_store("sarah")

    def rows(self, store, table):
        with contextlib.closing(sqlite3.connect(store.storage_path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]

    def assert_erased(self, store, *texts):
        data = Path(store.storage_path).read_bytes()
        for text in texts:
            self.assertNotIn(text.encode(), data, text)

    def assert_tombstone(self, raw, reason):
        tombstone = json.loads(raw)["forgotten"]
        self.assertEqual((tombstone["reason"], tombstone["by"]), (reason, "operator"))
        self.assertTrue(tombstone["at"])


class ForgetFactTests(_StateCase):
    def add(self, value="zebrasecret", **fields):
        return self.facts.add_fact("quaggatopic", value, source_note="okapinote",
                                   metadata={"k": "tapirmeta"}, **fields)

    def test_gone_from_every_read_path_with_tombstone(self):
        fact_id = self.add(source_episode_id=7)
        before = self.facts.get_fact(fact_id)
        self.assertEqual(self.facts.forget_fact(fact_id, "wrong"), 1)
        for active_only in (True, False):
            self.assertEqual(self.facts.retrieve(active_only=active_only), [])
        self.assertIsNone(self.facts.get_fact(fact_id))
        self.assertEqual(self.facts.summary(), "")
        self.assertEqual(semantic_fact_summary("sarah"), "")
        self.assertEqual(_semantic_fact_summary("zebrasecret", "sarah"), "")
        self.assertEqual(render_facts("sarah", self.facts.retrieve(
            active_only=False, include_forgotten=True)), "")
        self.assertEqual(render_facts("sarah", [before | {"status": "forgotten"}]), "")

        (row,) = self.rows(self.facts, "facts")
        self.assertEqual((row["status"], row["topic"], row["value"], row["source_note"],
                          row["source_episode_id"]), ("forgotten", "", "", None, 7))
        self.assertTrue(row["superseded_at"])
        self.assert_tombstone(row["metadata_json"], "wrong")
        self.assert_erased(self.facts, "zebrasecret", "quaggatopic", "okapinote", "tapirmeta")
        self.assertEqual(self.facts.forget_fact(fact_id, "again"), 0)
        self.assertEqual(self.facts.forget_fact(999, "missing"), 0)

    def test_secure_delete_overwrites_without_compaction(self):
        fact_id = self.add("zebrasecret" * 20)
        with patch("modules.memory.semantic_memory.compact_after_erase"):
            self.facts.forget_fact(fact_id, "wrong")
        self.assert_erased(self.facts, "zebrasecret", "okapinote")

    def test_copies_left_by_earlier_rewrites_are_erased(self):
        ids = [self.add(f"zebrasecret{n} " * 30, person_id=f"p{n}") for n in range(8)]
        for fact_id in ids:
            self.facts.retract_fact(fact_id, "a longer retraction reason " * 5, "operator")
        for fact_id in ids:
            self.facts.forget_fact(fact_id, "wrong")
        self.assert_erased(self.facts, "zebrasecret", "quaggatopic", "okapinote", "tapirmeta")

    def test_whole_topic_forgets_every_revision_in_scope_only(self):
        self.add("zebraold")
        newest = self.add("zebranew")
        self.facts.retract_fact(newest, "no", "operator")
        current = self.add("zebracurrent")
        other_person = self.add("keptperson", person_id="alice")
        other_topic = self.facts.add_fact("pet", "keptpet")
        self.assertEqual(self.facts.forget_fact(current, "wrong", whole_topic=True), 3)
        self.assertEqual({f["fact_id"] for f in self.facts.retrieve(active_only=False)},
                         {other_person, other_topic})
        self.assert_erased(self.facts, "zebraold", "zebranew", "zebracurrent")

    def test_single_forget_keeps_older_revisions_inactive(self):
        old = self.add("older")
        new = self.add("newer")
        self.assertEqual(self.facts.forget_fact(new, "wrong"), 1)
        self.assertEqual(self.facts.retrieve(), [])
        self.assertEqual(self.facts.get_fact(old)["value"], "older")

    def test_empty_reason_writes_nothing(self):
        fact_id = self.add()
        episode_id = self.episodes.record("task", "walrus")
        before = [self.rows(self.facts, "facts"), self.rows(self.episodes, "episodes")]
        for reason in ("", "   ", None):
            with self.assertRaises(ValueError):
                self.facts.forget_fact(fact_id, reason)
            with self.assertRaises(ValueError):
                self.episodes.forget_episode(episode_id, reason)
        self.assertEqual(before, [self.rows(self.facts, "facts"), self.rows(self.episodes, "episodes")])

    def test_other_character_untouched(self):
        other = get_semantic_store("tama")
        other_episodes = get_episodic_store("tama")
        other.add_fact("quaggatopic", "kept")
        other_episodes.record("task", "kept")
        self.facts.forget_fact(self.add(), "wrong", whole_topic=True)
        self.episodes.forget_episode(self.episodes.record("task", "walrus"), "wrong")
        self.assertEqual([f["value"] for f in other.retrieve()], ["kept"])
        self.assertEqual([e["content"] for e in other_episodes.retrieve()], ["kept"])


class ForgetEpisodeTests(_StateCase):
    def test_gone_from_every_read_path_with_tombstone(self):
        episode_id = self.episodes.record("task", "walrussecret", metadata={"k": "narwhalmeta"})
        fact_id = self.facts.add_fact("t", "v", source_episode_id=episode_id)
        self.assertEqual(self.episodes.forget_episode(episode_id, "private"), 1)
        self.assertEqual(self.episodes.retrieve(), [])
        self.assertEqual(self.episodes.retrieve("task"), [])
        self.assertIsNone(self.episodes.get_by_id(episode_id))
        self.assertEqual(self.episodes.summary(), "")
        self.assertEqual(episodic_memory_summary("sarah"), "")
        self.assertEqual(_memory_reminder_summary("task", "sarah"), "")

        (row,) = self.rows(self.episodes, "episodes")
        self.assertEqual((row["content"], row["kind"]), ("", "task"))
        self.assert_tombstone(row["metadata_json"], "private")
        self.assert_erased(self.episodes, "walrussecret", "narwhalmeta")
        self.assertEqual(self.facts.get_fact(fact_id)["source_episode_id"], episode_id)
        self.assertEqual(self.episodes.forget_episode(episode_id, "again"), 0)
        self.assertEqual(self.episodes.forget_episode(999, "missing"), 0)

    def test_secure_delete_overwrites_without_compaction(self):
        episode_id = self.episodes.record("task", "walrussecret" * 20)
        with patch("modules.memory.episodic_memory.compact_after_erase"):
            self.episodes.forget_episode(episode_id, "private")
        self.assert_erased(self.episodes, "walrussecret")

    def test_empty_content_without_tombstone_stays_visible(self):
        episode_id = self.episodes.record("task", "")
        self.assertEqual(self.episodes.get_by_id(episode_id)["content"], "")

    @unittest.skipIf(sarah_soul_mcp is None, "install requirements-soul-mcp.txt")
    def test_soul_recall_omits_forgotten_rows(self):
        identity = get_identity_state("sarah")
        identity.add_interest("dispatch")
        self.episodes.forget_episode(self.episodes.record("beacon", "beacon one"), "private")
        self.facts.forget_fact(self.facts.add_fact("beacon", "beacon two"), "private")
        result = sarah_soul_mcp.recall(identity, {"query": "beacon"})
        self.assertEqual((result["episodes"], result["facts"]), ([], []))


class OperatorCommandTests(_StateCase):
    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue(), err.getvalue()

    def test_list_and_forget(self):
        fact_id = self.facts.add_fact("pet", "zebrasecret", source_kind="user_stated")
        self.facts.add_fact("food", "soup", person_id="person-1")
        episode_id = self.episodes.record("task", "walrussecret " + "y" * 300, source="cli")

        code, out, _ = self.ctl("facts")
        self.assertEqual(code, 0)
        self.assertRegex(out, rf'#{fact_id}  active  user_stated  0\.50  "pet"  "zebrasecret"  general')
        self.assertIn("person-1", out)
        self.assertNotIn("soup", self.ctl("facts", "--topic", "pet")[1])
        code, out, _ = self.ctl("episodes", "--query", "walrus")
        self.assertIn("walrussecret", out)
        self.assertNotIn("y" * 200, out)

        for argv in (("forget-fact", str(fact_id)), ("forget-episode", str(episode_id))):
            code, out, err = self.ctl(*argv, "--reason", " ")
            self.assertEqual((code, out), (1, ""))
            code, out, err = self.ctl(*argv, "--reason", "private")
            self.assertEqual(code, 0, err)
            self.assertIn("Forgot 1", out)
            self.assertNotIn("secret", out + err)
            self.assertEqual(self.ctl(*argv, "--reason", "private")[0], 1)

        self.assertNotIn(f"#{fact_id} ", self.ctl("facts")[1])
        self.assertIn(f"#{fact_id}  forgotten", self.ctl("facts", "--history")[1])
        self.assertEqual(self.ctl("episodes")[1], "No episodes.\n")

    def test_limit_can_exceed_model_recall_cap(self):
        for n in range(60):
            self.facts.add_fact(f"t{n}", "v")
        self.assertEqual(len(self.ctl("facts", "--limit", "100")[1].splitlines()), 60)

    def test_subprocess_uses_state_dir_and_character(self):
        store = get_semantic_store("tama")
        fact_id = store.add_fact("pet", "zebrasecret")

        def run(*argv):
            return subprocess.run([sys.executable, "-B", str(CTL), "-c", "tama", *argv],
                                  capture_output=True, text=True, timeout=30)

        self.assertIn("zebrasecret", run("facts").stdout)
        done = run("forget-fact", str(fact_id), "--reason", "private", "--whole-topic")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("zebrasecret", done.stdout + done.stderr + run("facts", "--history").stdout)

    def test_forgetting_is_not_a_model_tool(self):
        register_all_tools()
        self.assertEqual([n for n in registry.get_all_tools() if "forget" in n], [])


if __name__ == "__main__":
    unittest.main()
