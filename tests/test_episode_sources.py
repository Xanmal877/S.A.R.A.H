"""Episodes by project and their original passage (#134)."""
import asyncio
import contextlib
import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.context import character_scope
from modules.files import shared
from modules.files.tools import local_caller
from modules.memory import conversation, episode_source, provenance
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.episodic_tools import record_episode
from modules.memory.semantic_memory import _clear_semantic_store_cache
from modules.soul.identity_state.identity_state import _clear_identity_state_cache
from modules.tools.executor import executor
from modules.tools.init_tools import register_all_tools

ME = "local:operator"
SAID = "Remember that we fixed the Lighthouse pump today"


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": str(self.root / "state-root"),
                                      "HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        register_all_tools()
        self.episodes = get_episodic_store("sarah")

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()

    @contextlib.contextmanager
    def request(self, words=SAID):
        """One request of the operator to a local model."""
        caller = provenance.caller_words.set((words,) if words else ())
        local = local_caller.set(True)
        try:
            with episode_source.request(), character_scope("sarah", ME):
                yield
        finally:
            local_caller.reset(local)
            provenance.caller_words.reset(caller)

    def call(self, tool, **args):
        return asyncio.run(executor.execute(tool, **args))

    def row(self, episode_id=1):
        return self.episodes.get_by_id(episode_id)

    def share_notes(self, text="alpha\nthe pump seal was worn\nomega\n"):
        folder = self.root / "work" / "notes"
        folder.mkdir(parents=True)
        (folder / "pump.md").write_text(text)
        shared.share(str(folder))
        return folder


class Recording(Case):
    def test_the_runtime_links_what_the_caller_said_and_keeps_no_copy(self):
        with self.request():
            self.call("record_episode", kind="task", content="Pump repaired", project="Lighthouse")
        row = self.row()
        self.assertEqual((row["project"], row["origin_kind"], row["origin_ref"]), ("lighthouse", "talk", ME))
        self.assertEqual(row["origin_sha256"], episode_source.digest(SAID))
        self.assertNotIn(SAID.encode(), Path(self.episodes.storage_path).read_bytes())

    def test_a_shared_file_read_in_the_request_is_the_source(self):
        folder = self.share_notes()
        with self.request():
            self.call("read_shared_file", path=str(folder / "pump.md"), start_line=2, lines=1)
            self.call("record_episode", kind="task", content="Seal was worn")
        row = self.row()
        self.assertEqual(row["origin_kind"], "file")
        self.assertEqual(row["origin_sha256"], episode_source.digest("the pump seal was worn"))

    def test_a_model_cannot_name_a_source_or_invent_a_project(self):
        with self.request(words=""):
            self.assertIn("Error", self.call("record_episode", kind="task", content="x",
                                             origin_ref="/etc/passwd"))
            said = self.call("record_episode", kind="task", content="y", project="nowhere")
        self.assertIn("No project was saved", said)
        self.assertEqual((self.row()["project"], self.row()["origin_kind"]), (None, None))

    def test_a_project_in_a_shared_folder_needs_no_words(self):
        folder = self.root / "work" / "code"
        (folder / "heron" / ".git").mkdir(parents=True)
        shared.share(str(folder))
        with self.request(words=""):
            record_episode("task", "z", project="Heron")
        self.assertEqual(self.row()["project"], "heron")

    def test_an_old_database_loads_and_gets_the_columns(self):
        self.episodes.record("note", "old one")
        conn = sqlite3.connect(self.episodes.storage_path)
        conn.execute("DROP INDEX idx_episodes_char_project")
        for column in ("project", "origin_kind", "origin_ref", "origin_sha256"):
            conn.execute(f"ALTER TABLE episodes DROP COLUMN {column}")
        conn.commit()
        conn.close()
        self.assertIsNone(self.row()["project"])
        self.episodes.record("note", "new one", project="Heron")
        self.assertEqual(self.row(2)["project"], "heron")
        self.assertEqual(self.row()["content"], "old one")


class Searching(Case):
    def note(self, content, project, day, person=ME):
        self.episodes.record("note", content, project=project, person_id=person,
                             recorded_at=f"2026-12-{day:02}T12:00:00")

    def setUp(self):
        super().setUp()
        self.note("pump fixed", "Lighthouse", 20)
        self.note("pump painted", "Lighthouse", 28)
        self.note("lens cleaned", "lighthouse", 28, person="discord:2")
        self.note("seeds sown", "garden", 28)

    def test_the_operator_searches_by_project_date_and_person(self):
        code, out = self.ctl("episodes", "--project", "LIGHTHOUSE", "--since", "2026-12-25",
                             "--person", ME)
        self.assertEqual(code, 0, out)
        self.assertIn("pump painted", out)
        for other in ("pump fixed", "lens cleaned", "seeds sown"):
            self.assertNotIn(other, out)

    def test_the_read_only_tool_searches_by_project_within_its_caller(self):
        with self.request():
            found = self.call("retrieve_episodes", project="Lighthouse")
        self.assertIn("pump fixed", found)
        self.assertIn("[project: lighthouse]", found)
        self.assertNotIn("lens cleaned", found)
        self.assertNotIn("seeds sown", found)


class OriginalPassage(Case):
    def source(self, episode_id=1):
        return self.ctl("episodes", "source", str(episode_id))

    def from_file(self):
        folder = self.share_notes()
        with self.request():
            self.call("read_shared_file", path=str(folder / "pump.md"), start_line=2, lines=1)
            self.call("record_episode", kind="task", content="Seal was worn")
        return folder, folder / "pump.md"

    def assert_refused(self, why):
        code, out = self.source()
        self.assertEqual(code, 1, out)
        self.assertIn(why, out)
        self.assertNotIn("seal was worn", out)

    def test_a_talk_is_read_while_it_is_there(self):
        with self.request():
            record_episode("task", "Pump repaired")
        conversation.record_turn("sarah", ME, SAID, "Noted.")
        code, out = self.source()
        self.assertEqual(code, 0, out)
        self.assertIn(SAID, out)
        conversation.forget_conversation("sarah")
        self.assertIn("gone", self.source()[1])

    def test_a_file_is_read_only_while_it_fits_and_is_shared(self):
        folder, note = self.from_file()
        code, out = self.source()
        self.assertEqual(code, 0, out)
        self.assertIn("the pump seal was worn", out)
        self.assertNotIn("alpha", out)
        note.write_text("alpha\nsomething else\n")
        self.assert_refused("changed")
        note.unlink()
        self.assert_refused("gone")
        shared.unshare(str(folder))
        self.assert_refused("not shared")

    def test_a_link_in_place_of_the_file_or_its_folder_is_not_followed(self):
        folder, note = self.from_file()
        outside = self.root / "outside.md"
        outside.write_text(note.read_text())
        note.unlink()
        note.symlink_to(outside)
        self.assert_refused("link")
        note.unlink()
        folder.rename(folder.parent / "moved")
        folder.symlink_to(folder.parent / "moved")
        self.assert_refused("link")

    def test_an_action_outcome_leads_back_to_its_proposal(self):
        from modules.soul.action_proposals import get_action_proposal_store

        proposal = {"id": "p1", "tool": "run_command", "args": {"command": "true"}, "outcome": "done"}
        self.episodes.record("action", "Ran it", origin=episode_source.action(proposal))
        with patch.object(get_action_proposal_store("sarah"), "get", return_value=proposal):
            code, out = self.source()
        self.assertEqual(code, 0, out)
        self.assertIn('"command": "true"', out)
        self.assertIn("gone", self.source()[1])

    def test_an_archive_message_needs_its_index_in_a_shared_folder(self):
        folder = self.share_notes()
        index = folder / "index.db"
        conn = sqlite3.connect(index)
        conn.execute("CREATE VIRTUAL TABLE msg USING fts5(text)")
        conn.execute("INSERT INTO msg VALUES ('we chose the brass seal')")
        conn.commit()
        conn.close()
        ref = json.dumps({"index": str(index), "rowid": 1})
        self.episodes.record("note", "Brass", origin=("archive", ref,
                                                      episode_source.digest("we chose the brass seal")))
        self.assertIn("we chose the brass seal", self.source()[1])
        shared.unshare(str(folder))
        self.assertIn("not shared", self.source()[1])

    def test_no_source_and_no_memory_are_said_plainly(self):
        self.episodes.record("note", "bare")
        self.assertIn("No source was kept", self.source()[1])
        self.assertIn("never existed", self.source(99)[1])


class Forgetting(Case):
    def test_forgetting_drops_the_source_and_every_other_way_to_the_passage(self):
        with self.request():
            record_episode("task", "Pump repaired", project="Lighthouse")
            record_episode("note", "He cares about the pump")
        conversation.record_turn("sarah", ME, SAID, "Noted.")
        code, out = self.ctl("forget-episode", "1", "--reason", "private")
        self.assertEqual(code, 0, out)
        conn = sqlite3.connect(self.episodes.storage_path)
        rows = conn.execute("SELECT project, origin_kind, origin_ref, origin_sha256 FROM episodes").fetchall()
        conn.close()
        self.assertEqual(rows, [(None, None, None, None), (None, "forgotten", None, None)])
        for number, why in ((1, "forgotten"), (2, "forgotten")):
            code, out = self.ctl("episodes", "source", str(number))
            self.assertEqual(code, 1, out)
            self.assertIn(why, out)
            self.assertNotIn(SAID, out)

    def test_expiry_drops_the_source_too(self):
        self.episodes.record("note", "old", recorded_at="2020-01-01T00:00:00", project="heron",
                             origin=("talk", ME, episode_source.digest(SAID)))
        code, out = self.ctl("expire", "--older-than", "30", "--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.episodes.linked(), [])

    def test_forgotten_words_in_a_file_are_not_reachable_through_another_memory(self):
        folder = self.share_notes()
        with self.request():
            self.call("read_shared_file", path=str(folder / "pump.md"))
            self.call("record_episode", kind="task", content="Something about maintenance")
        from modules.memory.forget_quotes import erase_quotes

        erase_quotes("sarah", ["the pump seal was worn"])
        code, out = self.ctl("episodes", "source", "1")
        self.assertEqual(code, 1, out)
        self.assertIn("forgotten", out)
        self.assertEqual(self.row()["content"], "Something about maintenance")


class Speed(Case):
    def test_a_project_search_of_20000_episodes_stays_under_50_ms(self):
        conn = self.episodes._connect()
        with conn:
            conn.executemany(
                "INSERT INTO episodes (recorded_at, character_id, person_id, kind, content, source, project) "
                "VALUES (?, 'sarah', ?, 'note', ?, 'cli', ?)",
                [(f"2026-{i % 12 + 1:02}-{i % 28 + 1:02}T12:00:00", ME, f"made-up episode {i} " * 4,
                  f"p{i % 10}") for i in range(20_000)])
        conn.close()
        times = []
        for _ in range(5):
            start = time.perf_counter()
            found = self.episodes.retrieve(project="p3", since="2026-03-01", about=ME, limit=50)
            times.append(time.perf_counter() - start)
        self.assertEqual(len(found), 50)
        self.assertLess(min(times), 0.05)


if __name__ == "__main__":
    unittest.main()
