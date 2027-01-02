"""One project's things never turn up in another (#195)."""
import ast
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from modules.context import assemble_character_context
from modules.memory import provenance, recall
from modules.memory.about import about
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.episodic_tools import record_episode, retrieve_episodes
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.memory.semantic_tools import add_semantic_fact, consolidate_episode, retrieve_facts
from modules.snapshot import content
from modules.soul.identity_state.identity_state import active_person_id

REPO = Path(__file__).resolve().parents[1]


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        patcher = patch.dict("os.environ", {"HOME": folder, "SARAH_STATE_DIR": f"{folder}/.sarah"})
        patcher.start()
        self.addCleanup(patcher.stop)
        for clear in (_clear_episodic_store_cache, _clear_semantic_store_cache):
            clear()
            self.addCleanup(clear)
        self.facts = get_semantic_store("sarah")
        self.episodes = get_episodic_store("sarah")

    def said(self, words):
        token = provenance.caller_words.set((words,))
        self.addCleanup(provenance.caller_words.reset, token)

    def two_ports(self):
        self.facts.assert_fact("server port", "8000", project="falcon")
        self.facts.assert_fact("server port", "9000", project="otter")

    def values(self, question, **kind):
        return [row["value"] for row in self.facts.retrieve(terms=recall.terms(question), **kind)]


class Scope(Home):
    def test_one_topic_holds_a_fact_per_project_and_one_without(self):
        self.two_ports()
        self.facts.assert_fact("server port", "80")
        self.assertEqual({row["value"] for row in self.facts.retrieve(limit=9)}, {"8000", "9000", "80"})

    def test_a_named_project_never_gets_another_ones_rows(self):
        self.two_ports()
        self.facts.assert_fact("server port", "80")
        self.episodes.record("task", "moved the server port", project="falcon")
        self.episodes.record("task", "closed the server port", project="otter")
        self.assertEqual(self.values("the server port in Falcon?"), ["8000", "80"])
        rows = self.episodes.retrieve(terms=recall.terms("falcon server port"))
        self.assertEqual([row["project"] for row in rows], ["falcon"])

    def test_without_a_project_a_scoped_row_says_its_project(self):
        self.two_ports()
        said = retrieve_facts(query="server port")
        self.assertIn("[project: falcon]", said)
        self.assertIn("[project: otter]", said)

    def test_context_and_its_general_rows_leave_other_projects_out(self):
        self.two_ports()
        self.episodes.record("task", "otter release notes are late", project="otter", salience=1.0)
        self.episodes.record("task", "bought milk", salience=0.1)
        text = assemble_character_context(request="what is the falcon server port?", local_model=True)
        self.assertIn("8000", text)
        self.assertNotIn("9000", text)
        self.assertNotIn("release notes", text)

    def test_the_model_tools_scope_by_his_words(self):
        self.two_ports()
        self.said("What port does falcon use?")
        self.assertNotIn("9000", retrieve_facts(query="port"))
        self.episodes.record("task", "otter restarted", project="otter")
        self.assertNotIn("otter", retrieve_episodes())

    def test_a_write_takes_the_project_from_his_words(self):
        self.episodes.record("task", "started", project="falcon")
        self.said("In falcon the build takes ten minutes")
        add_semantic_fact("build time", "ten minutes")
        record_episode("task", "the build was slow")
        self.assertEqual(self.facts.retrieve()[0]["project"], "falcon")
        self.assertEqual(self.episodes.retrieve(query="slow")[0]["project"], "falcon")

    def test_a_consolidated_fact_keeps_the_episodes_project(self):
        number = self.episodes.record("task", "deploys go out on friday", project="otter")
        consolidate_episode(number, "deploy day", "friday")
        self.assertEqual(self.facts.retrieve()[0]["project"], "otter")

    def test_a_model_cannot_set_the_project(self):
        add_semantic_fact("deploy day", "friday", metadata=json.dumps({"project": "otter", "why": "x"}))
        fact = self.facts.retrieve()[0]
        self.assertNotIn("project", fact)
        self.assertEqual(fact["metadata"], {"why": "x"})

    def test_old_rows_load_unchanged(self):
        self.facts.assert_fact("pet", "cat", metadata={"k": "v"})
        fact = self.facts.retrieve()[0]
        self.assertNotIn("project", fact)
        self.assertEqual(fact["metadata"], {"k": "v"})
        self.episodes.record("task", "old")
        with sqlite3.connect(self.episodes.storage_path) as conn:
            conn.execute("DROP INDEX idx_episodes_char_project")
            conn.execute("ALTER TABLE episodes DROP COLUMN project")
        self.assertEqual(len(self.episodes.retrieve(terms=recall.terms("old falcon"), scope={"falcon"})), 1)

    def test_a_snapshot_carries_the_project(self):
        self.two_ports()
        path = Path(self.facts.storage_path)
        rows = content.rows_of(path, path.name, "sarah", sealed=False)
        self.assertIn(b"falcon", content.database_bytes(path.name, rows))

    def test_forgetting_a_topic_stays_in_its_project(self):
        self.two_ports()
        number = next(row["fact_id"] for row in self.facts.retrieve() if row["value"] == "8000")
        self.facts.forget_fact(number, "wrong", whole_topic=True)
        self.assertEqual([row["value"] for row in self.facts.retrieve()], ["9000"])

    def test_her_own_name_is_no_project(self):
        self.episodes.record("task", "fixed a test", project="S.A.R.A.H")
        self.facts.assert_fact("server port", "9000", project="otter")
        self.assertEqual(self.values("S.A.R.A.H., which server port?"), ["9000"])

    def test_another_person_and_project_together(self):
        self.facts.assert_fact("port", "1", project="falcon", person_id="discord:2")
        token = active_person_id.set("discord:1")
        self.addCleanup(active_person_id.reset, token)
        self.assertNotIn("[port]", retrieve_facts(query="falcon port"))


class Asked(Home):
    ANSWERS = {"source", "time", "subject", "method", "confidence", "visibility"}

    def test_every_returned_record_answers_the_same_six_questions(self):
        number = self.episodes.record("task", "started", source="chat", project="falcon", local_only=True)
        consolidate_episode(number, "start", "done")
        self.facts.assert_fact("pet", "cat", source_note="he said", source_kind="user_stated")
        records = self.facts.retrieve() + self.episodes.retrieve()
        answers = [about(record) for record in records]
        self.assertEqual([set(answer) for answer in answers], [self.ANSWERS] * 3)
        self.assertTrue(all(answer["time"] and answer["source"] for answer in answers))
        self.assertEqual(answers[-1]["subject"]["project"], "falcon")
        self.assertEqual(answers[-1]["visibility"], "this computer only")
        self.assertEqual({answer["source"] for answer in answers[:2]}, {"he said", f"episode #{number}"})


class Workers(unittest.TestCase):
    def test_what_a_worker_printed_enters_no_memory(self):
        writers = {"record", "record_episode", "add_moment", "assert_fact", "add_fact", "add_semantic_fact",
                   "consolidate_episode", "wonder"}
        for path in (REPO / "modules" / "workers").glob("*.py"):
            calls = {getattr(node.func, "attr", getattr(node.func, "id", None))
                     for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Call)}
            self.assertFalse(calls & writers, path.name)


if __name__ == "__main__":
    unittest.main()
