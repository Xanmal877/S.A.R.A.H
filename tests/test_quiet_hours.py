"""#97: the operator's quiet hours and focus switch. Before, a round started at
03:00 whatever the owner wanted and her notifications arrived at once. The clock,
model, screen and notify-send are stand-ins; nothing is shown or captured."""
import asyncio
import contextlib
import io
import json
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
from mainAgent import SarahStateMachine
from modules import operator_stop, watchdog
from modules.perception import screen_grant
from modules.system import notifications

ALL_DAY = [{"days": list(range(7)), "from": start, "to": end}
           for start, end in (("00:00", "12:00"), ("12:00", "00:00"))]


class Home(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = home / ".sarah"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(home), SARAH_STATE_DIR=str(self.root)))

    def set_quiet(self, periods=ALL_DAY, focus_until=None):
        (self.root / "quiet_hours.json").write_text(json.dumps(
            {"version": 1, "periods": periods, "focus_until": focus_until}))

    def machine(self):
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent = None
        machine.reflection_scheduler = None
        machine.screen_watcher = Mock(maybe_capture=AsyncMock(), granted=True, skipped=None,
                                      last_capture_ok=True)
        machine._do_reflection = AsyncMock(return_value=True)
        machine._setup_scheduler()
        self.addAsyncCleanup(machine.reflection_scheduler.shutdown)
        return machine


class Scheduling(Home):
    async def asyncSetUp(self):
        self.driver = self.machine()
        self.scheduler = self.driver.reflection_scheduler
        self.second = 1000.0
        self.scheduler.clock_fn = lambda: self.second

    async def tick(self, after=0.0):
        self.second += after
        await self.scheduler.maybe_perceive()
        await self.scheduler.maybe_reflect()
        await asyncio.sleep(0)

    def calls(self):
        return (self.driver._do_reflection.await_count,
                self.driver.screen_watcher.maybe_capture.await_count)

    async def test_nothing_starts_while_quiet_and_one_round_follows(self):
        self.set_quiet()
        for _ in range(5):
            await self.tick(60)
        self.assertEqual(self.calls(), (0, 0))
        diagnostics = self.scheduler.get_diagnostics()
        self.assertEqual((diagnostics["reflection_status"], diagnostics["perception_status"]),
                         ("quiet", "quiet"))
        self.assertEqual(sum(diagnostics["quiet_held_back"].values()), 5)
        record = {"reflection_status": "quiet", "perception_status": "quiet"}
        degraded, detail = watchdog.component_outcomes(record)
        self.assertFalse(degraded)
        self.assertIn("reflection=quiet", detail)
        beat = baseAgent._scheduler_heartbeat(self.driver)
        self.assertEqual(beat["quiet_held_back"], diagnostics["quiet_held_back"])
        self.set_quiet(periods=[])
        await self.tick()
        await self.tick(1)
        await self.tick(1)
        self.assertEqual(self.driver._do_reflection.await_count, 1)

    async def test_a_running_round_finishes(self):
        gate = asyncio.Event()

        async def slow():
            await gate.wait()
            return True

        self.scheduler.reflection_fn = slow
        self.assertTrue(await self.scheduler.maybe_reflect())
        await asyncio.sleep(0)
        self.set_quiet()
        self.assertEqual(self.scheduler.get_diagnostics()["reflection_status"], "unknown")
        gate.set()
        await asyncio.wait_for(self.scheduler._reflection_task, 5)
        self.assertEqual(self.scheduler._reflection_status, "ok")

    async def test_no_quiet_file_means_no_quiet_and_an_unreadable_one_means_quiet(self):
        await self.tick()
        self.assertEqual(self.calls(), (1, 1))
        (self.root / "quiet_hours.json").write_text("{not json")
        with self.assertLogs("QuietHours", "WARNING"):
            await self.tick(120)
        self.assertEqual(self.calls(), (1, 1))
        from modules import quiet_hours
        self.assertEqual(quiet_hours.quiet(), quiet_hours.UNREADABLE)


class Clock(Home):
    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)
        self.enterContext(patch.dict(os.environ, TZ="America/Denver"))
        time.tzset()

    def at(self, *parts, fold=0):
        return datetime(*parts, fold=fold).astimezone()

    def test_a_period_across_midnight_belongs_to_the_day_it_starts(self):
        from modules import quiet_hours
        quiet_hours.add("mon-fri", "22:00", "7:00")
        for quiet, moment in ((True, (2026, 12, 30, 3, 0)), (True, (2026, 12, 30, 22, 0)),
                              (False, (2026, 12, 30, 7, 0)), (False, (2026, 12, 30, 21, 59)),
                              (True, (2027, 1, 2, 3, 0)), (False, (2027, 1, 2, 23, 0)),
                              (False, (2027, 1, 4, 3, 0))):
            with self.subTest(moment=moment):
                self.assertEqual(quiet_hours.quiet(self.at(*moment)) is not None, quiet)

    def test_local_times_hold_across_a_daylight_saving_change(self):
        from modules import quiet_hours
        quiet_hours.add("daily", "22:00", "07:00")
        for day in (13, 14, 15):
            seven = datetime(2027, 3, day, 7, 0).astimezone(timezone.utc)
            self.assertIsNotNone(quiet_hours.quiet(seven - timedelta(minutes=1)))
            self.assertIsNone(quiet_hours.quiet(seven))

    def test_focus_lasts_real_hours_across_a_clock_change(self):
        from modules import quiet_hours
        start = datetime(2027, 3, 14, 8, 30, tzinfo=timezone.utc)
        until = quiet_hours.focus_on(2, now=start)
        self.assertEqual(until - start, timedelta(hours=2))
        self.assertEqual(f"{until:%H:%M}", "04:30")
        self.assertIsNotNone(quiet_hours.quiet(start + timedelta(minutes=119)))
        self.assertIsNone(quiet_hours.quiet(start + timedelta(hours=2)))


class Commands(Home):
    def run_ctl(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *words]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()

    def test_add_list_remove_and_clear(self):
        self.assertEqual(self.run_ctl("quiet", "add", "fri-mon", "22:00", "07:00")[0], 0)
        self.assertIn("1. mon,fri,sat,sun 22:00-07:00", self.run_ctl("quiet", "list")[1])
        for words in (("add", "noday", "22:00", "07:00"), ("add", "mon", "25:00", "07:00"),
                      ("add", "mon", "07:00", "07:00"), ("remove", "2"), ("add", "mon")):
            with self.subTest(words=words):
                self.assertEqual(self.run_ctl("quiet", *words)[0], 1)
        self.assertEqual(self.run_ctl("quiet", "remove", "1")[0], 0)
        self.assertIn("No quiet periods", self.run_ctl("quiet", "list")[1])

    def test_focus_needs_one_to_twelve_hours(self):
        for hours in ("0", "13"):
            self.assertEqual(self.run_ctl("focus", "on", "--hours", hours)[0], 1)
        self.assertEqual(self.run_ctl("focus", "on", "--hours", "3")[0], 0)
        self.assertIn("quiet: focus until", self.run_ctl("status")[1])
        self.assertIn("Focus is off", self.run_ctl("focus", "off")[1])
        self.assertIn("was not on", self.run_ctl("focus", "off")[1])
        self.assertNotIn("quiet:", self.run_ctl("status")[1])

    def test_clear_is_the_way_out_of_an_unreadable_file(self):
        (self.root / "quiet_hours.json").write_text("[]")
        self.assertIn("unreadable", self.run_ctl("quiet", "list")[1])
        self.assertEqual(self.run_ctl("quiet", "add", "mon", "1:00", "2:00")[0], 1)
        self.assertEqual((self.root / "quiet_hours.json").read_text(), "[]")
        self.assertEqual(self.run_ctl("quiet", "clear")[0], 0)
        self.assertIn("now: not quiet", self.run_ctl("quiet", "list")[1])


class Notifications(Home):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.returncode = 0
        self.enterContext(patch.object(notifications.shutil, "which", return_value="/usr/bin/notify-send"))
        self.enterContext(patch.object(notifications.subprocess, "run", side_effect=self.notify_send))
        self.enterContext(patch.object(notifications, "_retry_at", 0.0, create=True))

    def notify_send(self, argv, **_):
        self.sent.append((argv[2], argv[-2], argv[-1]))
        return subprocess.CompletedProcess(argv, self.returncode, "", "no desktop")

    def test_a_model_cannot_break_quiet_even_with_critical(self):
        self.set_quiet()
        result = notifications.send_notification("wake up", "now", "critical")
        self.assertEqual(self.sent, [])
        self.assertTrue(result.startswith("Held"))
        self.assertFalse(notifications.deliver_held())

    def test_runtime_critical_and_operator_messages_pass(self):
        self.set_quiet()
        with notifications.from_runtime():
            notifications.send_notification("disk full", "", "critical")
            notifications.send_notification("routine", "", "normal")
        screen_grant.grant(1)
        screen_grant.end("revoked by the operator")
        self.assertEqual([title for _, title, _ in self.sent],
                         ["disk full", "S.A.R.A.H. screen", "S.A.R.A.H. screen"])

    def test_one_bounded_summary_when_quiet_ends(self):
        self.set_quiet()
        for number in range(23):
            notifications.send_notification(f"note {number}", "<b>")
        self.set_quiet(periods=[])
        self.assertTrue(notifications.deliver_held())
        self.assertFalse(notifications.deliver_held())
        [(urgency, title, body)] = self.sent
        self.assertEqual((urgency, title), ("normal", "S.A.R.A.H.: 20 notice(s) held during quiet time"))
        self.assertNotIn("note 2:", body)
        self.assertIn("note 3: &lt;b&gt;", body)
        self.assertIn("note 22", body)
        self.assertIn("3 older one(s) were not kept.", body)

    def test_a_failed_delivery_or_a_stop_keeps_the_queue(self):
        self.set_quiet()
        notifications.send_notification("kept")
        self.set_quiet(periods=[])
        operator_stop.stop("test")
        self.assertFalse(notifications.deliver_held())
        operator_stop.resume()
        self.returncode = 1
        self.assertFalse(notifications.deliver_held())
        self.assertFalse(notifications.deliver_held())
        self.assertEqual(len(self.sent), 1)
        self.returncode = 0
        notifications._retry_at = 0.0
        self.assertTrue(notifications.deliver_held())
        self.assertIn("kept", self.sent[-1][2])

    def test_an_unreadable_queue_is_kept_aside_and_reported(self):
        (self.root / "held_notifications.json").write_text("{broken")
        with self.assertLogs("Notifications", "WARNING"):
            self.assertTrue(notifications.deliver_held())
        self.assertIn("could not be read", self.sent[0][2])
        [aside] = self.root.glob("held_notifications.json.unreadable-*")
        self.assertEqual(aside.read_text(), "{broken")

    async def test_the_daemon_tick_delivers_them(self):
        self.set_quiet()
        notifications.send_notification("from the night")
        self.set_quiet(periods=[])
        agent = SimpleNamespace(character_id="sarah", currentTask="", soul=Mock(), watchdog=Mock(),
                                stateMachine=Mock(StateMachineLogic=AsyncMock()))

        async def run():
            with patch.object(baseAgent.asyncio, "sleep", side_effect=asyncio.CancelledError), \
                    patch.object(baseAgent, "_tick_body", AsyncMock()), \
                    patch.object(baseAgent, "_check_tool_dispatch", AsyncMock(return_value=("ok", 0))), \
                    patch.object(baseAgent, "_watchdog_heartbeat", return_value={}):
                with self.assertRaises(asyncio.CancelledError):
                    await baseAgent._tick_loop(agent, Mock(status={}))

        await asyncio.wait_for(run(), 5)
        self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()
