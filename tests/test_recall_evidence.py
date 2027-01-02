# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Direct recall labels evidence and joins only the visible sides of a matched conflict."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, nullcontext
from unittest.mock import patch

from modules.memory import episodic_memory, local_mark, project_scope, semantic_memory
from modules.mind import keep
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID as OWNER

EARLIER = "2025-02-03T08:00:00"
LATER = "2025-02-04T08:00:00"
SOURCES = (
    ("amethyst", "user_stated", "he said so"),
    ("beryl", "inferred", "I inferred"),
    ("cobalt", "generated", "generated"),
    ("diamond", "tool_evidence", "tool evidence"),
    ("emerald", None, "source unknown"),
)


class RecallEvidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for patcher in (
            patch.dict(os.environ, {"SARAH_STATE_DIR": temp.name}),
            patch.dict(semantic_memory._semantic_stores, clear=True),
            patch.dict(episodic_memory._episodic_stores, clear=True),
            patch.object(project_scope, "_shared_names", return_value=frozenset()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.facts = semantic_memory.get_semantic_store("sarah")
        self.episodes = episodic_memory.get_episodic_store("sarah")

    def legacy(self, store, table, key, number):
        """A pre-provenance row has NULL in the new column; ordinary writes cannot make one."""
        self.assertIsNotNone(number)
        with closing(sqlite3.connect(store.storage_path)) as conn, conn:
            conn.execute(f"UPDATE {table} SET source_kind = NULL WHERE {key} = ?", (number,))

    def test_facts_keep_their_provenance_without_implying_certainty(self):
        for topic, kind, label in SOURCES:
            with self.subTest(kind=kind):
                number = self.facts.add_fact(topic, "filed in the cabinet", person_id=OWNER,
                                             source_kind=kind or "user_stated", source_note="his words",
                                             created_at=EARLIER)
                if kind is None:
                    self.legacy(self.facts, "facts", "fact_id", number)
                row, = keep.remembers("sarah", topic)
                self.assertEqual((row.text, row.source, row.at), (f"{topic}: filed in the cabinet", label, EARLIER))

    def test_episode_keeps_historical_text_date_and_provenance(self):
        for topic, kind, label in SOURCES:
            with self.subTest(kind=kind):
                quoted = kind in (None, "user_stated")
                content = f'He said: "The {topic} was missing."' if quoted else f"{topic} missing."
                number = self.episodes.record("conversation", content, source="his words" if quoted else "archive",
                                              person_id=OWNER,
                                              source_kind=kind or "user_stated", recorded_at=EARLIER)
                if kind is None:
                    self.legacy(self.episodes, "episodes", "id", number)
                row, = keep.remembers("sarah", topic)
                expected = "tool receipt" if kind == "tool_evidence" else label
                self.assertEqual((row.text, row.at, row.id), (content, EARLIER, number))
                self.assertEqual(row.source, f"what you remember from Feb 3; {expected}")

    def test_current_belief_does_not_overwrite_a_historical_statement(self):
        content = 'He said: "The keycard is upstairs."'
        number = self.episodes.record("conversation", content, source="his words", person_id=OWNER,
                                      source_kind="user_stated", recorded_at=EARLIER)
        self.facts.add_fact("keycard", "upstairs", person_id=OWNER, source_kind="user_stated", created_at=EARLIER)
        self.facts.add_fact("keycard", "downstairs", person_id=OWNER, source_kind="tool_evidence", created_at=LATER)
        fact, episode = keep.remembers("sarah", "keycard")
        self.assertEqual((fact.text, fact.source, fact.at), ("keycard: downstairs", "tool evidence", LATER))
        self.assertEqual((episode.text, episode.source, episode.id),
                         (content, "what you remember from Feb 3; he said so", number))

    def test_conversation_receipts_are_labelled_only_when_a_deed_was_recorded(self):
        self.episodes.record("conversation", "Pottery impressed her.", source="her own rule", person_id=OWNER,
                             source_kind="tool_evidence", metadata={"tools": []}, recorded_at=EARLIER)
        plain, = keep.remembers("sarah", "pottery")
        self.assertEqual(plain.source, "what you remember from Feb 3; source unknown")
        self.episodes.record("conversation", 'He said: "Start the kiln." Start kiln: it failed.',
                             source="his words", person_id=OWNER, source_kind="user_stated",
                             metadata={"tools": ["start_kiln"]}, local_only=True, recorded_at=EARLIER)
        with local_mark.scope(False):
            self.assertEqual(keep.remembers("sarah", "kiln"), [])
        with local_mark.scope(True):
            mixed, = keep.remembers("sarah", "kiln")
        self.assertEqual(mixed.source, "what you remember from Feb 3; he said so; tool receipt")
        self.assertIn("it failed", mixed.text)

    def test_cloud_cannot_reattach_either_local_only_side(self):
        for topic, hidden in (("dentist", "standing"), ("optician", "hypothesis")):
            with self.subTest(hidden=hidden):
                stated, guessed = f"{topic} on Monday", f"{topic} on Tuesday"
                with local_mark.scope(True, hidden == "standing"):
                    self.facts.add_fact(topic, stated, person_id=OWNER, source_kind="user_stated", created_at=EARLIER)
                with local_mark.scope(True, True) if hidden == "hypothesis" else nullcontext():
                    self.facts.add_fact(topic, guessed, person_id=OWNER, source_kind="inferred",
                                        keep_stated=True, created_at=LATER)
                with local_mark.scope(False):
                    cloud = keep.remembers("sarah", topic)
                    cloud_question = keep.which_to_ask("create_goal", {"title": topic}, cloud)
                visible, private = (guessed, stated) if hidden == "standing" else (stated, guessed)
                only, = cloud
                self.assertIn(visible, only)
                self.assertNotIn(private, only)
                self.assertFalse(hasattr(only, "sides"))
                self.assertEqual(cloud_question, "")
                with local_mark.scope(True) as reader:
                    local, = keep.remembers("sarah", topic)
                    self.assertTrue(reader.marked)
                self.assertEqual(local.values, (stated, guessed))
                self.assertIn("not settled", local)

    def pair(self, topic, first, second, *, person=OWNER, project=""):
        one = self.facts.add_fact(topic, first, person_id=person, project=project,
                                  source_kind="user_stated", created_at=EARLIER)
        other = self.facts.add_fact(topic, second, person_id=person, project=project,
                                    source_kind="generated", keep_stated=True, created_at=LATER)
        return one, other

    def test_conflict_reads_only_matched_person_and_project_without_second_scan(self):
        matched = self.pair("meeting", "Monday", "Tuesday", project="night")
        self.pair("meeting", "Wednesday", "Tuesday morning", project="atlas")
        self.pair("meeting", "Friday", "Tuesday afternoon", person="visitor", project="night")
        self.pair("lunch", "noon", "one")
        reads, read_rows = [], semantic_memory.read_rows

        def trace(*args, **kwargs):
            rows = read_rows(*args, **kwargs)
            reads.append({row["fact_id"] for row in rows})
            return rows

        with patch.object(semantic_memory, "read_rows", side_effect=trace):
            # "night" names the project but is not a recall term; only the hypothesis matches.
            found = keep.remembers("sarah", "night Tuesday")
        self.assertEqual(reads, [set(matched)])
        memory, = found
        self.assertEqual(memory.values, ("Monday", "Tuesday"))
        self.assertEqual([side.at for side in memory.sides], [EARLIER, LATER])
        self.assertIn("he said so", memory)
        self.assertIn("generated", memory)
        self.assertIn("unconfirmed", memory)
        self.assertEqual(keep.which_to_ask("create_goal", {"title": "meeting"}, found),
                         "Which is it: Monday, or Tuesday? I am not doing it on a guess.")
        public, = self.facts.retrieve(person_id=OWNER, topic="meeting", hypotheses=True, scope={"night"})
        self.assertEqual(public["hypothesis"], "Tuesday")
        self.assertNotIn("hypothesis_detail", public)
