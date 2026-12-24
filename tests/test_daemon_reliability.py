"""Luna reliability review (~/XT/notes/sarah-1224/audit-reliability.md): restore
cannot run under a starting daemon, interactive chat ends at end of input,
failing reflections back off, and the manual launcher keeps ~/.sarah private."""
import asyncio
import contextlib
import io
import itertools
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules import backup
from modules.memory.json_file_store import StateBusy, daemon_lock
from modules.reflection import scheduler as scheduler_module
from modules.reflection.scheduler import BACKOFF_AFTER, BACKOFF_CAP_S, ReflectionScheduler

ROOT = Path(__file__).resolve().parents[1]


class _Home(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home / ".sarah"
        self.env = {**os.environ, "HOME": str(self.home), "SARAH_STATE_DIR": str(self.root)}
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), SARAH_STATE_DIR=str(self.root)))


class DaemonLock(_Home):
    def test_only_one_holder_at_a_time(self):
        with daemon_lock():
            with self.assertRaises(StateBusy):
                with daemon_lock():
                    pass
        with daemon_lock():
            pass
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)

    def test_restore_is_refused_while_a_daemon_holds_the_state(self):
        (self.root / "state" / "sarah").mkdir(parents=True)
        (self.root / "state" / "sarah" / "conversations.json").write_text('{"version": 1, "people": {}}')
        saved = backup.create_backup()
        out, err = io.StringIO(), io.StringIO()
        with daemon_lock(), patch.object(sarah_ctl, "_daemon_status", return_value=(1, "not running", "none")), \
                patch.object(sys, "argv", ["sarah_ctl", "restore", str(saved), "--yes"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        self.assertEqual(code, 1)
        self.assertIn("Refused: a Sarah daemon or a restore is using", err.getvalue())
        self.assertEqual(list(self.root.glob("state.before-restore-*")), [])

    def test_a_second_daemon_does_not_start(self):
        with daemon_lock():
            done = subprocess.run([sys.executable, "-B", str(ROOT / "main.py")], cwd=ROOT, env=self.env,
                                  capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 1, done.stderr[-500:])
        self.assertIn("Not starting: a Sarah daemon or a restore is using", done.stderr)


class InteractiveEnd(_Home):
    def test_end_of_input_leaves_instead_of_looping(self):
        done = subprocess.run([sys.executable, "-B", str(ROOT / "sarah_cli.py")], cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.assertNotIn("EOF when reading a line", done.stdout)


class ReflectionBackoff(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())))

    async def run_for(self, seconds, results):
        now = 0.0
        calls = []

        async def reflect():
            calls.append(now)
            return next(results)

        scheduler = ReflectionScheduler(None, reflect, reflection_interval_s=60.0, clock_fn=lambda: now,
                                        perception_interval_s=float("inf"))
        while now <= seconds:
            if await scheduler.maybe_reflect():
                await scheduler._reflection_task
            now += 10
        await scheduler.shutdown()
        return calls

    async def test_a_dead_model_is_asked_less_and_less(self):
        calls = await self.run_for(4 * 3600, iter(lambda: False, None))
        gaps = [b - a for a, b in zip(calls, calls[1:])]
        self.assertEqual(gaps[:BACKOFF_AFTER - 1], [60.0] * (BACKOFF_AFTER - 1))
        self.assertEqual(gaps[BACKOFF_AFTER - 1:BACKOFF_AFTER + 2], [120.0, 240.0, 480.0])
        self.assertEqual(max(gaps), BACKOFF_CAP_S)
        self.assertLess(len(calls), 30)

    async def test_one_success_restores_the_normal_pace(self):
        results = itertools.chain([False] * (BACKOFF_AFTER + 2), itertools.repeat(True))
        calls = await self.run_for(3 * 3600, results)
        gaps = [b - a for a, b in zip(calls, calls[1:])]
        self.assertEqual(gaps[-3:], [60.0] * 3)

    def test_the_warning_is_logged_once_per_run_of_failures(self):
        scheduler = ReflectionScheduler(None, None)
        with self.assertLogs(scheduler_module.logger, "WARNING") as logs:
            for _ in range(BACKOFF_AFTER + 5):
                scheduler._count_reflection(False)
        self.assertEqual(len(logs.output), 1)


class Launcher(_Home):
    def test_the_manual_launcher_creates_a_private_home(self):
        done = subprocess.run(["bash", "-c", "umask 022; exec bash sarah_daemon.sh status"], cwd=ROOT,
                              env=self.env, capture_output=True, text=True, timeout=30)
        self.assertIn("not running", done.stdout)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)


if __name__ == "__main__":
    unittest.main()
