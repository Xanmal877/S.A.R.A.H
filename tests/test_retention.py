"""MEM-10/SEC-14: the operator can expire old memories and finished proposals
(`sarah_ctl.py expire --older-than DAYS`). Without --yes it only counts; with
it, old episodes and ended fact revisions keep tombstones, finished proposals
(and the output recorded on them) are dropped, and nothing that is active,
pending, approved or interrupted is touched."""
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.memory.episodic_memory import EpisodicMemoryStore, _clear_episodic_store_cache
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.soul.action_proposals import ActionProposalStore, _clear_action_proposal_store_cache

OLD = "2026-01-02T03:04:05.000000"
ARGS = {"command": "ls ~/Downloads", "use_sudo": False}


class Expire(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_action_proposal_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        self.episodes = EpisodicMemoryStore("sarah")
        self.old_episode = self.episodes.record("task", "OLD-EPISODE-FIXTURE at the clinic", recorded_at=OLD)
        self.new_episode = self.episodes.record("task", "NEW-EPISODE-FIXTURE today")
        self.facts = SemanticMemoryStore("sarah")
        self.ended = self.facts.add_fact("tea", "OLD-REVISION-FIXTURE green")
        self.current = self.facts.add_fact("tea", "black")
        self.old_active = self.facts.add_fact("pet", "a cat named Miso")
        with contextlib.closing(sqlite3.connect(self.facts.storage_path)) as conn, conn:
            conn.execute("UPDATE facts SET superseded_at=? WHERE fact_id=?", (OLD, self.ended))
            conn.execute("UPDATE facts SET created_at=? WHERE fact_id=?", (OLD, self.old_active))
        self.proposals = self.make_proposals()

    def make_proposals(self):
        store = ActionProposalStore("sarah")
        ids = {name: store.propose("run_command", dict(ARGS, command=f"ls {name}"))
               for name in ("rejected", "ran", "approved", "interrupted", "recent")}
        store.reject(ids["rejected"])
        for name in ("ran", "approved", "interrupted"):
            store.approve(ids[name])
        for name in ("ran", "interrupted"):
            self.assertNotIn("error", store.validate_and_consume(ids[name], "run_command",
                                                                 dict(ARGS, command=f"ls {name}")))
        store.record_outcome(ids["ran"], "OUTPUT-FIXTURE secret-report.pdf", success=True)
        with store._transaction():
            store._proposals[ids["interrupted"]]["runner"] = {"pid": 2 ** 22 + 7, "start": "gone"}
            for name in ("rejected", "ran", "approved", "interrupted"):
                entry = store._proposals[ids[name]]
                entry["created_at"] = OLD
                for change in entry["history"]:
                    change["at"] = OLD
            store._save()
        self.store = store
        return ids

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue(), err.getvalue()

    def files(self):
        return {p: p.read_bytes() for p in sorted(self.root.rglob("*")) if p.is_file() and p.suffix != ".lock"}

    def fact(self, fact_id):
        with contextlib.closing(sqlite3.connect(self.facts.storage_path)) as conn:
            return conn.execute("SELECT status, value FROM facts WHERE fact_id=?", (fact_id,)).fetchone()

    def test_without_yes_it_only_counts(self):
        before = self.files()
        code, out, err = self.ctl("expire", "--older-than", "30")
        self.assertEqual(code, 0, err)
        self.assertIn("2 finished proposals, 1 episodes, 1 old fact revisions. Nothing changed", out)
        self.assertEqual(self.files(), before)

    def test_old_records_go_and_live_ones_stay(self):
        code, out, err = self.ctl("expire", "--older-than", "30", "--yes")
        self.assertEqual(code, 0, err)
        self.assertIn("Expired 2 finished proposals, 1 episodes, 1 old fact revisions.", out)
        left = {pid for pid in self.proposals.values() if self.store.get(pid)}
        self.assertEqual(left, {self.proposals[n] for n in ("approved", "interrupted", "recent")})
        self.assertEqual(self.episodes.get_by_id(self.new_episode)["content"], "NEW-EPISODE-FIXTURE today")
        self.assertIsNone(self.episodes.get_by_id(self.old_episode))
        self.assertEqual(self.fact(self.ended), ("forgotten", ""))
        self.assertEqual(self.fact(self.current), ("active", "black"))
        self.assertEqual(self.fact(self.old_active), ("active", "a cat named Miso"))
        for text in (b"OUTPUT-FIXTURE", b"OLD-EPISODE-FIXTURE", b"OLD-REVISION-FIXTURE"):
            with self.subTest(text=text):
                self.assertEqual([p.name for p, data in self.files().items() if text in data], [])
        self.assertEqual(self.ctl("expire", "--older-than", "30")[1].split(":")[1].strip()[:41],
                         "0 finished proposals, 0 episodes, 0 old f")

    def test_a_day_count_below_one_is_refused(self):
        before = self.files()
        code, _, err = self.ctl("expire", "--older-than", "0", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("--older-than must be 1 day or more", err)
        self.assertEqual(self.files(), before)

    def test_an_empty_state_expires_nothing(self):
        with patch.dict(os.environ, SARAH_STATE_DIR=str(self.root.parent / "empty")):
            _clear_action_proposal_store_cache()
            _clear_episodic_store_cache()
            code, out, err = self.ctl("expire", "--older-than", "7", "--yes")
        self.assertEqual(code, 0, err)
        self.assertIn("Expired 0 finished proposals, 0 episodes, 0 old fact revisions.", out)


if __name__ == "__main__":
    unittest.main()
