"""#104: the daemon makes a daily backup by itself, proves it, keeps a bounded number
and says so. The thirty-day daemon test runs on the old code too and shows no backup."""
import asyncio
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import sarah_ctl
from agents import baseAgent
from modules import backup, operator_stop, restore_drill
from modules.hive import config
from modules.memory.semantic_memory import SemanticMemoryStore

try:
    from modules import auto_backup
except ImportError:  # the old code: only the daemon test can run, and it fails
    auto_backup = None

REPO = Path(__file__).resolve().parents[1]
START = datetime(2027, 1, 4, 12, 0, tzinfo=timezone.utc)
SECRETS = ("ollama_api_key", "hive_secret", "hive_key.pem", "hive_cert.pem")


def _passes(path, now=None):
    return True, ""


class Case(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / ".sarah"
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), SARAH_STATE_DIR=str(self.root)))
        self.enterContext(patch.object(config, "CONFIG_PATH", str(self.root / "hive_config.json")))
        self.enterContext(patch.dict("modules.memory.semantic_memory._semantic_stores", clear=True))
        SemanticMemoryStore("sarah").add_fact("tea", "likes green tea")
        for name in SECRETS:
            (self.root / name).write_text("TOP-SECRET")
        (self.root / "browser_profile").mkdir()
        (self.root / "browser_profile" / "Cookies").write_text("TOP-SECRET")
        self.backups = self.root / "backups"

    def quick(self):
        """Skip the drill's child process where the drill is not what is tested."""
        self.enterContext(patch.object(restore_drill, "run", _passes))

    def run_at(self, days=0.0):
        auto_backup.run_once(START + timedelta(days=days))

    def names(self, base=None):
        base = base or self.backups
        return sorted(p.name for p in base.iterdir()) if base.is_dir() else []

    def good(self):
        return [p.name for p in auto_backup.good(self.backups)]

    def ctl(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                patch("sys.argv", ["sarah_ctl", *argv]):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def line(self, days=0.0):
        with patch.object(auto_backup, "utc_now", lambda: START + timedelta(days=days)):
            return sarah_ctl._backup_status()


class Daemon(Case):
    def ticks(self, hours, seen):
        clock = [0.0]

        async def sleep(_):
            for task in asyncio.all_tasks() - {asyncio.current_task()}:
                await asyncio.wait_for(task, 5)
            clock[0] += 3600
            if clock[0] > hours * 3600:
                raise asyncio.CancelledError

        agent = SimpleNamespace(character_id="sarah", currentTask="", soul=Mock(), watchdog=Mock(),
                                stateMachine=Mock(StateMachineLogic=AsyncMock()))
        health = Mock(status={})
        with patch.object(baseAgent, "_tick_body", AsyncMock()), \
                patch.object(baseAgent, "_check_tool_dispatch", AsyncMock(return_value=("ok", 0))), \
                patch.object(baseAgent, "_watchdog_heartbeat",
                             lambda a, h, t: seen.append(dict(h.status)) or {}), \
                patch.object(baseAgent, "save_mental_state"), \
                patch.object(baseAgent.asyncio, "sleep", sleep), \
                patch.object(restore_drill, "run", _passes), \
                patch.object(time, "time", lambda: START.timestamp() + clock[0]), \
                patch.object(time, "clock_gettime", lambda _: clock[0]), \
                self.assertRaises(asyncio.CancelledError):
            asyncio.run(baseAgent._tick_loop(agent, health))

    def test_thirty_days_of_ticks_make_bounded_backups(self):
        seen = []
        self.ticks(30 * 24, seen)
        made = [name for name in self.names() if name.endswith("-auto")]
        self.assertGreaterEqual(len(made), 7)
        self.assertLessEqual(len(made), 7 + 4)
        self.assertEqual(seen[-1]["backup_status"], "ok")

    def test_the_first_run_waits_ten_minutes(self):
        now, runs = [0.0], []

        async def go():
            job = auto_backup.AutoBackup(clock_fn=lambda: now[0])
            for at in (0, 599, 660):
                now[0] = at
                status = {}
                job.poll(status)
                if job._task:
                    await asyncio.wait_for(job._task, 5)
                runs.append(job._task is not None)
                self.assertEqual(status, {"backup_status": "ok"})

        with patch.object(auto_backup, "run_once"):
            asyncio.run(go())
        self.assertEqual(runs, [False, False, True])


class Making(Case):
    def test_a_good_one_is_checked_drilled_and_holds_no_secret(self):
        self.run_at()
        self.assertEqual(self.good(), ["20270104T120000Z-auto"])
        made = self.backups / self.good()[0]
        self.assertEqual(backup.verify_backup(made), [])
        self.assertEqual(self.names(), [made.name])
        for path in made.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"TOP-SECRET", path.read_bytes(), path)
                self.assertNotIn(path.name, SECRETS)

    def test_one_a_day_by_the_stamp_so_a_restart_makes_no_second(self):
        self.quick()
        for days in (0, 0.5, 0.99):
            self.run_at(days)
        self.assertEqual(len(self.good()), 1)
        (self.root / auto_backup.SETTINGS).unlink()
        self.run_at(0.99)
        self.assertEqual(len(self.good()), 1)
        self.run_at(1.01)
        self.assertEqual(len(self.good()), 2)

    def damaged(self):
        real = backup.create_backup

        def create(dest, **options):
            made = real(dest, **options)
            next(made.rglob("*.sqlite")).write_bytes(b"damaged")
            return made

        return patch.object(backup, "create_backup", create)

    def test_damage_is_kept_once_said_plainly_and_removed_by_the_next_good_one(self):
        self.quick()
        with self.damaged(), self.assertLogs("AutoBackup", "WARNING"):
            self.run_at(0)
            self.run_at(1.5)
        self.assertEqual(self.names(), ["20270104T120000Z-auto"])
        self.assertEqual(self.good(), [])
        note = (self.backups / self.names()[0] / "FAILED.txt").read_text()
        self.assertIn("does not match what was written", note)
        self.assertEqual(auto_backup.health_state(START), "failed")
        self.assertIn("no good one yet", self.line(1.5))
        self.run_at(3)
        self.assertEqual(self.names(), ["20270107T120000Z-auto"])
        self.assertEqual(self.line(3), "good, 0 min old (1 kept)")

    def test_a_failed_drill_is_not_good(self):
        with patch.object(restore_drill, "run", lambda p, now=None: (False, "sarah facts: FAILED (x)")), \
                self.assertLogs("AutoBackup", "WARNING"):
            self.run_at()
        self.assertEqual(self.good(), [])
        self.assertIn("could not load it: sarah facts", self.line())

    def test_failure_after_a_good_one_deletes_nothing(self):
        self.quick()
        for day in range(8):
            self.run_at(day * 1.001)  # due only once more than a day has passed
        before = self.good()
        with self.damaged(), self.assertLogs("AutoBackup", "WARNING"):
            self.run_at(8.1)
        self.assertEqual(self.good(), before)
        self.assertRegex(self.line(11.1), r"^FAILED since 2027-01-12 .*, last good 4 days old: ")

    def test_old_after_three_days(self):
        self.quick()
        self.assertEqual(self.line(), "none yet")
        self.run_at()
        self.assertEqual(auto_backup.health_state(START + timedelta(days=2.9)), "ok")
        self.assertEqual(auto_backup.health_state(START + timedelta(days=3.1)), "old")

    def test_too_little_free_space_refuses_and_says_so(self):
        with patch.object(auto_backup.shutil, "disk_usage", return_value=Mock(free=2 ** 30)), \
                patch.object(backup, "create_backup") as create, self.assertLogs("AutoBackup", "WARNING"):
            self.run_at()
        create.assert_not_called()
        self.assertEqual(self.names(), [])
        self.assertIn("not enough free space: 1.0 GB free, 2.0 GB needed", self.line())

    def test_three_times_the_last_size_must_be_free(self):
        self.quick()
        self.run_at()
        with patch.object(auto_backup, "size_of", return_value=2 ** 30), \
                patch.object(auto_backup.shutil, "disk_usage", return_value=Mock(free=int(2.5 * 2 ** 30))), \
                self.assertLogs("AutoBackup", "WARNING"):
            self.run_at(2)
        self.assertEqual(len(self.good()), 1)
        self.assertIn("3.0 GB needed", self.line(2))

    def test_a_disk_that_fills_while_writing_leaves_nothing_half(self):
        with patch.object(backup, "_copy_sqlite", side_effect=OSError(28, "No space left on device")), \
                self.assertLogs("AutoBackup", "WARNING"):
            self.run_at()
        self.assertEqual(self.names(), [])
        self.assertIn("No space left", self.line())

    def test_an_operator_stop_before_or_during_is_not_a_failure(self):
        operator_stop.stop("maintenance")
        self.run_at()
        self.assertEqual(self.names(), [])
        operator_stop.resume()

        def stopping(path, now=None):
            operator_stop.stop("now")
            return True, ""

        with patch.object(restore_drill, "run", stopping):
            self.run_at()
        self.assertEqual(self.names(), [])
        self.assertEqual(self.line(), "none yet")

    def test_switched_off_and_on(self):
        self.quick()
        self.assertEqual(self.ctl("auto-backup", "off")[0], 0)
        self.run_at()
        self.assertEqual(self.names(), [])
        self.assertEqual(self.line(), "none yet; automatic backups are off")
        self.ctl("auto-backup", "on")
        self.run_at()
        self.assertEqual(len(self.good()), 1)

    def test_a_killed_run_is_cleaned_up_and_only_ours(self):
        killed = ("import os, signal\nfrom datetime import datetime\n"
                  "from modules import auto_backup, backup\n"
                  "def die(path, now=None):\n"
                  "    with backup.scratch_restore(path, now=now):\n"
                  "        os.kill(os.getpid(), signal.SIGKILL)\n"
                  "auto_backup.restore_drill.run = die\n"
                  f"auto_backup.run_once(datetime.fromisoformat('{START.isoformat()}'))\n")
        child = subprocess.run([sys.executable, "-c", killed], cwd=REPO, timeout=20)
        self.assertEqual(child.returncode, -9)
        self.assertEqual(self.names(), [".drill-20270104T120000Z", "20270104T120000Z-auto.partial"])
        self.assertEqual(self.good(), [])
        theirs = ["mine.partial", ".drill-20260101T000000Z", "20260101T000000Z"]
        for name in theirs:
            (self.backups / name).mkdir()
        self.quick()
        self.run_at(0.1)
        self.assertEqual(self.names(), sorted(theirs + ["20270104T142400Z-auto"]))

    def test_two_processes_never_run_at_once(self):
        self.quick()
        self.backups.mkdir()
        hold = ("import fcntl, os, sys\n"
                "fcntl.flock(os.open(sys.argv[1], os.O_RDONLY), fcntl.LOCK_EX)\n"
                "print('held', flush=True)\nsys.stdin.read()\n")
        with subprocess.Popen([sys.executable, "-c", hold, str(self.backups)], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as other:
            self.assertEqual(other.stdout.readline(), "held\n")
            self.run_at()
            self.assertEqual(self.names(), [])
            other.communicate("", timeout=10)
        self.run_at()
        self.assertEqual(len(self.good()), 1)


class Keeping(Case):
    def test_ninety_days(self):
        self.quick()
        owner = backup.create_backup(self.backups / "20260101T000000Z")
        named = backup.create_backup(self.backups / "before-upgrade")
        (self.backups / "20260102T000000Z-auto").mkdir()  # no manifest: never deleted
        for day in range(90):
            self.run_at(day * 1.001)
            self.assertLessEqual(len(self.good()), 11)
        days = [(auto_backup.made_at(p) - START).days for p in auto_backup.good(self.backups)]
        self.assertEqual(days[-7:], list(range(83, 90)))
        sundays = [(START + timedelta(days=d)).weekday() for d in days[:-7]]
        self.assertEqual(sundays, [6, 6, 6, 6])
        self.assertEqual([b - a for a, b in zip(days[:3], days[1:4])], [7, 7, 7])
        for path in (owner, named, self.backups / "20260102T000000Z-auto"):
            self.assertTrue(path.is_dir(), path)


class SecondCopy(Case):
    def setUp(self):
        super().setUp()
        self.quick()
        self.other = self.home / "other-disk"
        self.other.mkdir()

    def test_the_folder_is_checked_when_set(self):
        for argv, why in (([str(self.other)], "same disk"), ([str(self.home / "nope")], "is not there"),
                          ([str(self.root / "state"), "--same-disk"], "inside the state folder")):
            code, out = self.ctl("backup-copy", *argv)
            self.assertEqual(code, 1, out)
            self.assertIn(why, out)
        self.assertNotIn("copy", auto_backup.settings())

    def test_a_good_backup_is_copied_checked_bounded_and_secret_free(self):
        self.assertEqual(self.ctl("backup-copy", str(self.other), "--same-disk")[0], 0)
        (self.other / "holiday-photos").mkdir()
        for day in range(20):
            self.run_at(day * 1.001)
        self.assertEqual(self.names(self.other), sorted(self.good() + ["holiday-photos"]))
        for name in self.good():
            self.assertEqual(backup.verify_backup(self.other / name), [])
        for path in self.other.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"TOP-SECRET", path.read_bytes(), path)
        self.ctl("backup-copy", "--off")
        self.run_at(21)
        self.assertNotIn(self.good()[-1], self.names(self.other))

    def test_a_missing_disk_is_reported_and_the_backup_is_still_good(self):
        self.ctl("backup-copy", str(self.other), "--same-disk")
        self.other.rmdir()
        with self.assertLogs("AutoBackup", "WARNING"):
            self.run_at()
        self.assertFalse(self.other.exists())
        self.assertEqual(len(self.good()), 1)
        self.assertRegex(self.line(), r"^good, .*; second copy failed: .* is not there")

    def test_a_copy_that_does_not_match_is_not_kept(self):
        self.ctl("backup-copy", str(self.other), "--same-disk")
        with patch.object(backup, "_stage", lambda made, partial, names: partial.mkdir()), \
                self.assertLogs("AutoBackup", "WARNING"):
            self.run_at()
        self.assertEqual(self.names(self.other), [])
        self.assertIn("the copy does not match", self.line())


class Listing(Case):
    def test_all_are_listed_with_kind_and_verdict(self):
        self.assertIn("No backups", self.ctl("backups")[1])
        self.quick()
        self.run_at()
        backup.create_backup(self.backups / "20260101T000000Z")
        (self.backups / "half").mkdir()
        code, out = self.ctl("backups")
        self.assertEqual(code, 0)
        rows = {line.split()[-1]: line for line in out.splitlines()}
        self.assertRegex(rows["20270104T120000Z-auto"], r"^2027-01-04 .* MB  automatic  good ")
        self.assertRegex(rows["20260101T000000Z"], r"by hand +good ")
        self.assertRegex(rows["half"], r"by hand +failed ")
        self.assertIn("backup: good", self.ctl("status")[1])


if __name__ == "__main__":
    unittest.main()
