"""What the simulated month found (#110), and a one-day run of it."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import retention
from modules.inner_world import daemon
from modules.inner_world.home import load_home
from modules.soul.goals import _clear_goal_store_cache, commitment, get_goal_store

ROOT = Path(__file__).resolve().parents[1]


class Findings(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        _clear_goal_store_cache()
        self.addCleanup(_clear_goal_store_cache)

    def test_files_a_killed_write_left_are_removed_and_nothing_else(self):
        folder = self.root / "state" / "sarah"
        folder.mkdir(parents=True)
        old = time.time() - 7200
        left = [self.root / "tmpab12_cd3", folder / "tmpzzzzzzzz", self.root / ".heartbeat-q4yz6lvg"]
        kept = [folder / "goals.json", self.root / "heartbeat.json", folder / "tmp-notes",
                folder / "tmpfreshone"]
        for path in (*left, *kept):
            path.write_text("x")
            if path.name != "tmpfreshone":
                os.utime(path, (old, old))
        retention.remove_leftovers()
        self.assertEqual([p.exists() for p in left], [False] * 3)
        self.assertEqual([p.exists() for p in kept], [True] * 4)

    def test_a_damaged_commitment_file_does_not_stop_goal_work(self):
        goal = get_goal_store("sarah").create_goal("Tidy up", source="user", status="active")
        path = self.root / "state" / "sarah" / "commitment.json"
        path.write_text("{damaged")
        with self.assertLogs("Commitment", "WARNING"):
            self.assertEqual(commitment.choose_goal("sarah")["selected"]["goal_id"], goal)
        self.assertEqual([p.read_text() for p in path.parent.glob("commitment.json.unreadable-*")],
                         ["{damaged"])

    def test_a_full_disk_does_not_end_her_inner_world_for_the_run(self):
        world = daemon.LiveWorld("sarah", load_home())
        with patch.object(daemon.store, "save_state", side_effect=OSError(28, "No space left")), \
                self.assertLogs("inner_world", "WARNING") as logs:
            world.save()
            world.save()
        self.assertEqual((world.broken, len(logs.records)), (False, 1))
        with patch.object(daemon.store, "save_state") as saved:
            world.save()
        saved.assert_called_once()


class OneDay(unittest.TestCase):
    def test_a_day_with_every_fault(self):
        done = subprocess.run([sys.executable, "-B", "-m", "tests.soak", "--days", "1"], cwd=ROOT,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout[-4000:] + done.stderr[-4000:])
        self.assertIn("1 kills", done.stdout)
        self.assertIn("--- FINDINGS (0)", done.stdout)


if __name__ == "__main__":
    unittest.main()
