"""Faster prompts and fewer writes (#128). They count reads and writes, not time."""
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest import mock

from modules import usage
from modules.context import assemble_character_context
from modules.memory import episodic_memory, local_mark, recall
from modules.memory import json_file_store
from modules.memory.sqlite_reader import read_rows
from modules.soul.goals import commitment
from modules.soul.identity_state.identity_state import active_person_id

WORDS = "garden gardening gardens backup backups lamp boat say says sayes ad ads y yes 5 5s 55 über übers".split()
ASKED = ("the garden backup", "say yes to the ads", "5 boats", "über lamps", "nothing here")


class _Isolated(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patched = mock.patch.dict(os.environ, {"SARAH_STATE_DIR": str(Path(folder.name).resolve())})
        patched.start()
        self.addCleanup(patched.stop)
        episodic_memory._clear_episodic_store_cache()
        self.addCleanup(episodic_memory._clear_episodic_store_cache)

    def filled(self, count=300):
        store, rng = episodic_memory.get_episodic_store("sarah"), random.Random(128)
        rows = [(f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}", "sarah",
                 rng.choice(("local:operator", None, "discord:1")), "task",
                 " ".join(rng.choice(WORDS) for _ in range(6)).capitalize() + f" row {i}.", "cli",
                 0.5, rng.choice((0.2, 0.9)), None, None, "inferred") for i in range(count)]
        conn = store._connect()
        with conn:
            conn.executemany(episodic_memory._INSERT, rows)
            conn.execute("UPDATE episodes SET local_only = 1 WHERE id % 7 = 0")
            conn.execute("UPDATE episodes SET local_only = 0 WHERE id % 11 = 0")
        conn.close()
        return store


def _every_row(store, *, person_id=None, limit=6, terms=None, **_):
    """retrieve as it was before #128: every row read whole, then filtered and ranked here."""
    sql = ("SELECT * FROM episodes WHERE character_id = 'sarah' AND (person_id = ? OR person_id IS NULL)")
    params = [person_id]
    if terms is not None:
        clause, extra = recall.like_clause(terms, ("content", "kind"))
        sql, params = f"{sql} AND {clause}", params + extra
    rows = read_rows(store.storage_path, sql + " ORDER BY salience DESC, recorded_at DESC, id DESC", params)
    seen = local_mark.visible([store._row_to_episode(row) for row in rows])
    found = list(seen)
    if terms is not None:
        found = recall.rank(found, terms, lambda e: f"{e['kind']} {e['content']}")
    return local_mark.Kept(local_mark.visible(found[:limit]), seen.kept)


class SamePrompt(_Isolated):
    def test_the_words_found_are_those_that_splitting_the_text_finds(self):
        rng, parts = random.Random(1), WORDS + ["x", "_", "-", "'s", "es", "s", " ", " ", "ß", "İ"]
        for _ in range(3000):
            text = "".join(rng.choice(parts) for _ in range(12))
            wanted = recall.terms(" ".join(rng.choice(WORDS) for _ in range(4)))
            matches, finder = recall._WordMatches(wanted), recall._finder(wanted)
            split = [w for w in recall._words(text) if matches[w]]
            found = [w for w in finder(text.casefold()) if matches[w]]
            self.assertEqual(found, split, (text, list(wanted)))

    def test_the_first_few_are_the_start_of_the_whole_ranking(self):
        rng = random.Random(2)
        for _ in range(400):
            records = [{"id": i, "topic": rng.choice(("a", "b", None)), "salience": rng.choice((0.1, 0.9)),
                        "source_kind": rng.choice(("user_stated", "inferred")),
                        "text": " ".join(rng.choice(WORDS) for _ in range(3))} for i in range(30)]
            wanted, limit = recall.terms(" ".join(rng.sample(WORDS, 3))), rng.randrange(1, 12)
            whole = recall.rank(records, wanted, lambda r: r["text"])
            self.assertEqual(recall.rank(records, wanted, lambda r: r["text"], limit), whole[:limit])

    def test_a_prompt_is_byte_for_byte_what_reading_every_row_gave(self):
        self.filled()
        active_person_id.set("local:operator")
        self.addCleanup(active_person_id.set, None)
        for local in (True, False):
            for asked in (None, *ASKED):
                now = assemble_character_context(local_model=local, request=asked)
                with mock.patch.object(episodic_memory.EpisodicMemoryStore, "retrieve", _every_row):
                    before = assemble_character_context(local_model=local, request=asked)
                if asked is not None:
                    self.assertEqual(now.encode(), before.encode(), (local, asked))
                    self.assertIn("[RELEVANT MEMORIES]", now)


class FewerReads(_Isolated):
    def built(self, **kwargs):
        store = self.filled()
        real = episodic_memory.EpisodicMemoryStore._row_to_episode
        with mock.patch.object(store, "_row_to_episode", side_effect=real) as made:
            found = store.retrieve(person_id="local:operator", limit=6, **kwargs)
        return found, made.call_count

    def test_a_search_by_words_reads_whole_only_what_it_returns(self):
        found, made = self.built(terms=recall.terms("garden backup"))
        self.assertEqual((len(found), made), (6, 6))

    def test_a_cloud_reader_does_not_read_the_whole_table_for_six_memories(self):
        with local_mark.scope(False):
            found, made = self.built()
        self.assertEqual((len(found), made), (6, 6))
        self.assertGreater(found.kept, 0)
        self.assertFalse([e for e in found if e["local_only"]])


class FewerWrites(_Isolated):
    def writes(self, action):
        real = json_file_store.os.replace
        with mock.patch.object(json_file_store.os, "replace", side_effect=real) as replaced:
            action()
        return replaced.call_count

    def test_bookkeeping_that_did_not_change_is_not_written_again(self):
        def count(by):
            with commitment.edit_state("sarah") as state:
                state["focus"] = by

        self.assertEqual(self.writes(lambda: count("goal-a")), 1)
        self.assertEqual(self.writes(lambda: count("goal-a")), 0)
        self.assertEqual(self.writes(lambda: count("goal-b")), 1)
        self.assertEqual(commitment.read_state("sarah")["focus"], "goal-b")

    def test_the_usage_file_holds_the_same_counts_without_layout_bytes(self):
        with usage._edit() as data:
            data["days"]["2026-01-01"] = {}
        text = (json_file_store.state_root() / usage.FILE).read_text()
        self.assertNotIn("\n", text)
        self.assertIn('"2026-01-01":{}', text)


if __name__ == "__main__":
    unittest.main()
