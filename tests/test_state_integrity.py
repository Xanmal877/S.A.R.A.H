"""Luna data-integrity review (~/XT/notes/sarah-1224/audit-data-integrity.md):
an unreadable mood save is kept, not overwritten; forgetting an episode also
forgets the facts consolidated from it; a restore that fails half-way puts
the previous state back."""
import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules import backup
from modules.memory.conversation import record_turn, recent_turns
from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.soul import persistence
from modules.soul.persistence import load_mental_state, save_mental_state


class _State(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.char = self.root / "state" / "sarah"
        self.char.mkdir(parents=True)


class _Mood:
    def to_dict(self):
        return {"needs": {"hunger": 0.5}}


class UnreadableMood(_State):
    def saves(self, text):
        path = self.char / "mental_state.json"
        path.write_text(text)
        self.assertEqual(load_mental_state(), {})
        save_mental_state(_Mood())
        return path, list(self.char.glob("mental_state.json.unreadable-*"))

    def test_a_broken_save_is_kept_aside(self):
        for text in ('{"needs": {"hunger": 0.4', '["not", "a", "state"]'):
            with self.subTest(text=text):
                path, aside = self.saves(text)
                self.assertEqual([p.read_text() for p in aside], [text])
                self.assertIn('"hunger": 0.5', path.read_text())
                for p in aside:
                    p.unlink()

    def test_it_is_never_overwritten_when_it_cannot_be_moved(self):
        with patch.object(persistence.os, "rename", side_effect=OSError("read-only")):
            path, aside = self.saves("{broken")
        self.assertEqual((path.read_text(), aside), ("{broken", []))
        load_mental_state()
        save_mental_state(_Mood())
        self.assertIn('"hunger": 0.5', path.read_text())

    def test_a_good_save_still_loads(self):
        save_mental_state(_Mood())
        self.assertEqual(load_mental_state(), {"needs": {"hunger": 0.5}})


class ForgetEpisodeFacts(_State):
    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue(), err.getvalue()

    def row(self, fact_id):
        with contextlib.closing(sqlite3.connect(self.facts.storage_path)) as conn:
            return conn.execute("SELECT status, value FROM facts WHERE fact_id=?", (fact_id,)).fetchone()

    def setUp(self):
        super().setUp()
        self.facts = SemanticMemoryStore("sarah")
        self.episode = EpisodicMemoryStore("sarah").record("task", "met Anna at the clinic on Friday")
        self.derived = self.facts.add_fact("anna", "Anna goes to the clinic on Fridays",
                                           source_episode_id=self.episode)
        self.other = self.facts.add_fact("tea", "prefers green tea")
        record_turn("sarah", "local:operator", "when is Anna busy?", "Anna goes to the clinic on Fridays", local=True)

    def test_the_consolidated_fact_and_its_copies_go_too(self):
        code, out, err = self.ctl("forget-episode", str(self.episode), "--reason", "private")
        self.assertEqual(code, 0, err)
        self.assertIn("Also forgot 1 fact(s) consolidated from it.", out)
        self.assertNotIn("clinic", out + err)
        self.assertEqual(self.row(self.derived), ("forgotten", ""))
        self.assertEqual(self.row(self.other), ("active", "prefers green tea"))
        self.assertNotIn("clinic", str(recent_turns("sarah", "local:operator", 10)))

    def test_an_episode_forgotten_before_this_fix_can_be_cleaned_up(self):
        EpisodicMemoryStore("sarah").forget_episode(self.episode, "earlier")
        code, out, err = self.ctl("forget-episode", str(self.episode), "--reason", "private")
        self.assertEqual(code, 0, err)
        self.assertIn("Forgot 0 episode row(s)", out)
        self.assertEqual(self.row(self.derived), ("forgotten", ""))
        self.assertEqual(self.ctl("forget-episode", str(self.episode), "--reason", "private")[0], 1)


class RestoreRollback(_State):
    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes() if p.is_file() else None
                for p in sorted(self.root.rglob("*"))}

    def test_a_failed_swap_puts_the_old_state_back(self):
        (self.char / "goals.json").write_text('{"version": 1, "goals": []}')
        (self.root / "hive_config.json").write_text('{"model": "old"}')
        made = backup.create_backup()
        (self.char / "goals.json").write_text('{"version": 1, "goals": ["newer"]}')
        (self.root / "hive_config.json").write_text('{"model": "newer"}')
        before = self.snapshot()
        real = os.rename

        def rename(src, dst):
            if Path(src).name == "hive_config.json" and "restoring" in str(src):
                raise OSError("disk went away")
            return real(src, dst)

        with patch.object(backup.os, "rename", side_effect=rename):
            with self.assertRaisesRegex(OSError, "disk went away"):
                backup.restore_backup(made)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(self.root.glob("*restor*")), [])


if __name__ == "__main__":
    unittest.main()
