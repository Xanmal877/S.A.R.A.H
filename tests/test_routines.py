"""Operator-made routines with a simulated clock (#154)."""
import asyncio
import os
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

from modules import operator_stop
from modules.routines import runner, store, tasks, triggers

ZONE = "Europe/Berlin"


def at(text, zone=ZONE, fold=0):
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone), fold=fold).timestamp()


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.dict(os.environ, {"SARAH_STATE_DIR": folder.name, "HOME": folder.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.now = at("2026-06-01T08:00")
        self.sent = []
        sender = mock.patch("modules.system.notifications.send_notification",
                            lambda *args: self.sent.append(args))
        sender.start()
        self.addCleanup(sender.stop)

    def add(self, name="r", trigger=None, task=None, **options):
        options.setdefault("zone", ZONE)
        return store.add("sarah", name, trigger or triggers.every(15), task or {"kind": "briefing"},
                         self.now, **options)

    def row(self, key=1):
        return store.find(store.load("sarah"), key)

    def runs(self, key=1):
        return self.row(key)["runs"]


class Triggers(Base):
    def times(self, trigger, zone, start, end):
        since, found = at(start, zone), []
        step = since
        while step < at(end, zone):
            step += 300
            due, _ = triggers.due_between(trigger, zone, since, step)
            if due:
                since, found = due, [*found, triggers.local(due, zone).strftime("%d %H:%M %z")]
        return found

    def test_a_skipped_time_runs_once_and_a_repeated_one_once(self):
        for zone, spring, autumn, clock in (
                (ZONE, ("2026-03-28T00:00", "2026-03-30T12:00"), ("2026-10-24T00:00", "2026-10-26T12:00"), "02:30"),
                ("America/New_York", ("2026-03-07T00:00", "2026-03-09T12:00"),
                 ("2026-10-31T00:00", "2026-11-02T12:00"), "01:30")):
            if zone != ZONE:
                spring_clock = "02:30"
            else:
                spring_clock = clock
            found = self.times(triggers.daily(spring_clock), zone, *spring)
            self.assertEqual([f[:2] for f in found], [spring[0][8:10], str(int(spring[0][8:10]) + 1).zfill(2),
                                                     spring[1][8:10]])
            self.assertEqual(found[1][3:8], "03:30")
            repeated = self.times(triggers.daily(clock), zone, *autumn)
            self.assertEqual(len(repeated), 3, repeated)

    def test_weekdays_once_interval_and_refusals(self):
        monday = at("2026-06-01T09:00")
        self.assertEqual(triggers.due_between(triggers.daily("09:00", "mon"), ZONE, self.now, monday + 86400),
                         (monday, 1))
        self.assertEqual(triggers.due_between(triggers.once("2026-06-01 09:00"), ZONE, self.now, monday)[0], monday)
        self.assertEqual(triggers.due_between(triggers.every(15), ZONE, 0, 2000), (1800, 2))
        for bad in (lambda: triggers.every(14), lambda: triggers.event("anything"),
                    lambda: self.add(zone="Mars/Base"), lambda: self.add(trigger=triggers.once("2020-01-01 00:00")),
                    lambda: self.add(max_runtime_s=601), lambda: self.add(retries=6)):
            self.assertRaises(ValueError, bad)


class Store(Base):
    def test_defaults_his_zone_and_at_most_twenty(self):
        with mock.patch.dict(os.environ, {"TZ": "Asia/Tokyo"}):
            row = self.add(zone=None)
        self.assertEqual((row["zone"], row["max_runtime_s"], row["retries"], row["on"]), ("Asia/Tokyo", 60, 2, True))
        for number in range(19):
            self.add(f"r{number}")
        self.assertRaisesRegex(ValueError, "20", self.add, "one more")

    def test_nothing_that_needs_approval_is_a_task_and_no_tool_makes_one(self):
        from modules.tools import init_tools  # noqa: F401
        from modules.tools.tool_registry import registry
        from modules.soul.action_proposals.action_proposals import READONLY_TOOLS
        self.assertLessEqual(set(tasks.TOOLS), READONLY_TOOLS)
        for tool in ("run_command", "restart_service", "retrieve_facts", "get_clipboard", "browser_read_page"):
            self.assertRaises(ValueError, self.add, task={"kind": "tool", "tool": tool})
        self.assertRaises(ValueError, self.add, task={"kind": "shell"})
        self.assertFalse([name for name in registry._tools if "routine" in name])


if __name__ == "__main__":
    unittest.main()
