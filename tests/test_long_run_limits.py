"""#86: the daemon's own log and diagnostic files stay bounded, and a suspend counts as elapsed time."""
import contextlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from modules.reflection.scheduler import ReflectionScheduler
from modules.watchdog import Watchdog

BIG = 3 * 1024 * 1024


class WatchdogFiles(unittest.TestCase):
    def fire(self, root):
        now = [0]
        guard = Watchdog(timeout_s=60, clock_fn=lambda: now[0], exit_fn=Mock(), poll_slice_s=120,
                         dump_path=str(root / "dump"), incident_path=str(root / "incident"))
        guard.arm()
        self.addCleanup(guard.disarm)
        now[0] = 61
        self.assertTrue(guard._fire())

    def test_a_big_file_is_set_aside_once_and_the_new_fire_is_still_recorded(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("dump", "incident"):
            (root / name).write_bytes(b"x" * BIG)
            (root / f"{name}.1").write_bytes(b"older")
        self.fire(root)
        self.assertIn("watchdog fire", (root / "dump").read_text())
        self.assertIn("no_progress", (root / "incident").read_text())
        for name in ("dump", "incident"):
            with self.subTest(name=name):
                self.assertLess((root / name).stat().st_size, BIG)
                self.assertEqual((root / f"{name}.1").stat().st_size, BIG)
        self.assertEqual(len(list(root.iterdir())), 4)

    def test_a_small_file_keeps_its_history(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "incident").write_text("prior\n")
        self.fire(root)
        self.assertTrue((root / "incident").read_text().startswith("prior\n{"))
        self.assertFalse((root / "incident.1").exists())


class DaemonLog(unittest.TestCase):
    def setUp(self):
        from modules import daemon_log
        self.cap = daemon_log.cap_daemon_log
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        (self.home / ".sarah").mkdir()
        self.log = self.home / ".sarah" / "daemon.log"

    @contextlib.contextmanager
    def opened(self, path, flags=os.O_APPEND):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600)
        try:
            yield fd
        finally:
            os.close(fd)

    def test_the_open_log_starts_over_and_keeps_one_older_copy(self):
        older = self.log.with_name("daemon.log.1")
        older.write_text("much older")
        with self.opened(self.log) as fd:
            os.write(fd, b"a" * 200)
            self.assertTrue(self.cap(fd, 100))
            os.write(fd, b"next line")
        self.assertEqual(self.log.read_bytes(), b"next line")
        self.assertEqual(older.read_bytes(), b"a" * 200)
        self.assertEqual(older.stat().st_mode & 0o777, 0o600)

    def test_a_small_log_is_left_alone(self):
        with self.opened(self.log) as fd:
            os.write(fd, b"a" * 50)
            self.assertFalse(self.cap(fd, 100))
        self.assertEqual(self.log.stat().st_size, 50)

    def test_only_the_daemon_log_is_ever_cut(self):
        self.log.write_text("small")
        other = self.home / "mine.txt"
        with self.opened(other) as fd:
            os.write(fd, b"a" * 200)
            self.assertFalse(self.cap(fd, 100))
        self.assertEqual(other.stat().st_size, 200)

    def test_a_log_not_opened_for_append_is_left_alone(self):
        with self.opened(self.log, 0) as fd:
            os.write(fd, b"a" * 200)
            self.assertFalse(self.cap(fd, 100))
        self.assertEqual(self.log.stat().st_size, 200)

    def test_a_link_at_the_older_name_is_replaced_not_followed(self):
        target = self.home / "precious"
        target.write_text("keep")
        self.log.with_name("daemon.log.1").symlink_to(target)
        with self.opened(self.log) as fd:
            os.write(fd, b"a" * 200)
            self.assertTrue(self.cap(fd, 100))
        self.assertEqual(target.read_text(), "keep")

    def test_the_tick_loop_applies_it(self):
        source = (Path(__file__).resolve().parents[1] / "agents" / "baseAgent.py").read_text()
        self.assertIn("            cap_daemon_log()", source)


class SuspendedClock(unittest.TestCase):
    def test_a_round_is_due_after_the_machine_slept_past_the_interval(self):
        boot = [1000.0]
        with patch("modules.reflection.scheduler.time.clock_gettime", side_effect=lambda clock: (
                boot[0] if clock == time.CLOCK_BOOTTIME else 50.0)), \
                patch("modules.reflection.scheduler.time.monotonic", return_value=50.0):
            scheduler = ReflectionScheduler(AsyncMock(), AsyncMock(), reflection_interval_s=60.0)
            scheduler._reflection_last_s = scheduler._now()
            self.assertFalse(scheduler.should_reflect())
            boot[0] += 8 * 3600
            self.assertTrue(scheduler.should_reflect())


if __name__ == "__main__":
    unittest.main()
