"""The daily briefing and inbox reminders (#112): fake clocks, a fake notifier, no model."""
import asyncio
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agents import baseAgent
from modules import operator_stop, quiet_hours, watchdog
from modules.memory.json_file_store import state_dir
from modules.system import notifications

MONDAY = date(2027, 3, 1)
_REAL_DELIVER = notifications._deliver


def at(day, clock):
    return datetime.fromisoformat(f"{day.isoformat()}T{clock}")


class Case(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.sent = []
        for patcher in (
                patch.dict(os.environ, {"SARAH_STATE_DIR": self.root, "HOME": self.root}),
                patch.object(notifications, "_deliver", self.desktop),
                patch.object(notifications.shutil, "which", return_value="/usr/bin/notify-send")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def desktop(self, title, message, urgency):
        self.sent.append((title, message))
        return notifications.SENT

    def send(self, title, message):
        return self.desktop(title, message, "normal")

    def due(self, moment, send=None):
        from modules import briefing
        briefing.send_due("sarah", moment, send or self.send)

    def add(self, text, person="local:operator", **fields):
        from modules.inbox import store
        return store.add("sarah", person, text, source="operator", **fields)[0]

    def schedule(self):
        from modules.inbox import schedule
        return schedule

    def titles(self):
        return [title for title, _ in self.sent]


class DaemonTest(Case):
    def test_a_timed_item_does_not_pass_in_silence(self):
        """Written as files, so the code before #112 loads the same state and stays silent."""
        folder = Path(state_dir("sarah"))
        folder.mkdir(parents=True)
        now = datetime.now() - timedelta(minutes=1)
        stamp = now.isoformat(timespec="seconds")
        item = {"id": 1, "kind": "task", "text": "call the vet", "project": "", "priority": "normal",
                "due": now.date().isoformat(), "at": f"{now:%H:%M}", "next_step": "", "state": "open",
                "source": "operator", "created": stamp, "changed": stamp, "history": []}
        (folder / "inbox.json").write_text(json.dumps(
            {"version": 1, "people": {"local:operator": {"count": 1, "items": [item]}}}))
        (folder / "briefing.json").write_text(json.dumps(
            {"version": 1, "at": "", "days": [0, 1, 2, 3, 4, 5, 6], "reminders": True, "sent": {}}))
        with patch.object(notifications, "send_notification", self.send):
            asyncio.run(self.one_tick())
        self.assertEqual(self.titles(), ["Reminder"])
        self.assertIn("call the vet", self.sent[0][1])

    async def one_tick(self):
        async def stop(_):
            raise asyncio.CancelledError

        agent = SimpleNamespace(character_id="sarah", currentTask="", soul=Mock(), watchdog=Mock(),
                                stateMachine=Mock(StateMachineLogic=AsyncMock()))
        with patch.object(baseAgent, "_tick_body", AsyncMock()), \
                patch.object(baseAgent, "_check_tool_dispatch", AsyncMock(return_value=("ok", 0))), \
                patch.object(baseAgent, "AutoBackup", Mock()), \
                patch.object(baseAgent.asyncio, "sleep", stop):
            with self.assertRaises(asyncio.CancelledError):
                await baseAgent._tick_loop(agent, Mock(status={}))
        for task in asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait_for(task, 5)

    def test_both_are_off_until_turned_on(self):
        self.add("pay rent", due=MONDAY.isoformat(), at="09:00", now=at(MONDAY, "07:00"))
        self.due(at(MONDAY, "09:00"))
        self.assertEqual(self.sent, [])

    def test_the_daemon_asks_once_a_minute(self):
        from modules import briefing
        clock = [0]
        asked = []

        async def run():
            daily = briefing.Daily("sarah", clock_fn=lambda: clock[0])
            for second in range(0, 181):
                clock[0] = second
                daily.poll()
                await daily._task

        with patch.object(briefing, "send_due", lambda *args: asked.append(args)):
            asyncio.run(run())
        self.assertEqual(len(asked), 4)


class BriefingScheduleTest(Case):
    def test_fourteen_days_of_sleep_and_restarts_give_one_per_wanted_day(self):
        self.schedule().set_briefing("sarah", "08:30", [0, 1, 2, 3, 4])
        awake = {0: [("00:00", "24:00")], 1: [("10:00", "11:00"), ("11:30", "23:00")],
                 2: [("06:00", "08:00"), ("12:00", "18:00")], 3: [("13:00", "23:00")],
                 4: [("08:30", "08:40"), ("08:40", "09:00"), ("09:00", "20:00")],
                 5: [("00:00", "24:00")], 6: []}
        got = []
        for number in range(14):
            day = MONDAY + timedelta(days=number)
            before = len(self.sent)
            for start, end in awake[day.weekday()]:
                moment = at(day, start)  # a restart: nothing is kept between calls
                last = at(day, "00:00") + timedelta(hours=int(end[:2]), minutes=int(end[3:]))
                while moment < last:
                    self.due(moment)
                    moment += timedelta(minutes=5)
            got.append(len(self.sent) - before)
        week = [1, 1, 1, 0, 1, 0, 0]  # Thursday: back more than 4 hours late
        self.assertEqual(got, week * 2)

    def test_it_is_not_sent_before_its_time_and_the_four_hours_cross_midnight(self):
        self.schedule().set_briefing("sarah", "23:00")
        self.due(at(MONDAY, "22:59"))
        self.assertEqual(self.sent, [])
        self.due(at(MONDAY + timedelta(days=1), "02:59"))
        self.assertEqual(self.titles(), ["Daily briefing"])

    def test_two_at_once_send_one(self):
        self.schedule().set_briefing("sarah", "08:30")
        gate = threading.Barrier(8)

        def run():
            gate.wait(5)
            self.due(at(MONDAY, "08:30"))

        threads = [threading.Thread(target=run) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(self.sent), 1)

    def test_a_failed_delivery_is_tried_three_times(self):
        self.schedule().set_briefing("sarah", "08:30")
        tries = []
        for minute in range(30, 50):
            self.due(at(MONDAY, f"08:{minute}"), lambda *a: tries.append(a) or "Error sending")
        self.assertEqual(len(tries), 3)

    def test_the_claim_is_made_before_sending(self):
        self.schedule().set_briefing("sarah", "08:30")

        def dies(title, message):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.due(at(MONDAY, "08:30"), dies)
        self.due(at(MONDAY, "08:31"))
        self.assertEqual(self.sent, [])

    def test_an_operator_stop_holds_it(self):
        self.schedule().set_briefing("sarah", "08:30")
        operator_stop.stop("testing")
        self.due(at(MONDAY, "08:30"))
        self.assertEqual(self.sent, [])
        operator_stop.resume()
        self.due(at(MONDAY, "10:00"))
        self.assertEqual(len(self.sent), 1)

    def test_focus_holds_it_like_every_notification(self):
        self.schedule().set_briefing("sarah", "08:30")
        quiet_hours.focus_on(1)
        self.due(datetime.combine(date.today(), datetime.min.time()).replace(hour=8, minute=30),
                 notifications.send_notification)
        self.assertEqual(self.sent, [])
        self.assertTrue(notifications.holding())
        quiet_hours.focus_off()
        self.assertTrue(notifications.deliver_held())
        self.assertIn("sarah_ctl.py brief for the rest", self.sent[0][1])

    def test_an_unreadable_settings_file_sends_nothing_and_is_left_alone(self):
        self.schedule().set_briefing("sarah", "08:30")
        path = self.schedule().path_for("sarah")
        path.write_text("{")
        with self.assertRaises(ValueError):
            self.due(at(MONDAY, "08:30"))
        self.assertEqual((self.sent, path.read_text()), ([], "{"))


class LocalTimeTest(Case):
    def setUp(self):
        super().setUp()
        patcher = patch.dict(os.environ, {"TZ": "America/Denver"})
        patcher.start()
        self.addCleanup(time.tzset)
        self.addCleanup(patcher.stop)
        time.tzset()

    def count_over(self, day):
        start = at(day, "00:00").timestamp()
        for step in range(0, 8 * 3600, 300):
            self.due(datetime.fromtimestamp(start + step))
        return sorted(self.titles())

    def test_a_clock_change_neither_doubles_nor_skips(self):
        self.schedule().set_reminders("sarah", True)
        for day, clock in ((date(2027, 3, 14), "02:30"), (date(2027, 11, 7), "01:30")):
            with self.subTest(day=day):
                self.sent.clear()
                self.schedule().set_briefing("sarah", clock)
                self.add(f"water {day}", due=day.isoformat(), at=clock, now=at(MONDAY, "07:00"))
                self.assertEqual(self.count_over(day), ["Daily briefing", "Reminder"])

    def test_snooze_in_the_repeated_hour_lands_later_not_earlier(self):
        from modules.inbox import commands, schedule
        now = datetime.fromtimestamp(at(date(2027, 11, 7), "01:10").timestamp() + 3600)
        changes = commands._snoozed("30m", now)
        due = schedule.moment(date.fromisoformat(changes["due"]), changes["at"])
        self.assertGreaterEqual(due, now.timestamp() + 1800)


class ReminderTest(Case):
    def setUp(self):
        super().setUp()
        self.schedule().set_reminders("sarah", True)

    def remind(self, clock, day=MONDAY):
        self.due(at(day, clock))
        return [message for _, message in self.sent]

    def timed(self, text, clock="15:00", **fields):
        return self.add(text, at=clock, now=at(MONDAY, "07:00"), **fields)

    def test_once_at_its_time(self):
        self.assertEqual(self.timed("call the vet")["due"], MONDAY.isoformat())
        self.assertEqual(self.remind("14:59"), [])
        self.assertEqual(self.remind("15:00"), ["15:00 call the vet"])
        self.assertEqual(self.remind("15:01"), ["15:00 call the vet"])

    def test_more_than_four_hours_late_is_only_overdue_in_the_briefing(self):
        from modules import briefing
        self.timed("call the vet")
        self.assertEqual(self.remind("19:01"), [])
        lines = briefing.build("sarah", at(MONDAY + timedelta(days=1), "08:00"))
        self.assertIn("  overdue since 2027-03-01 at 15:00: #1 call the vet", lines)

    def test_done_items_and_other_people_stay_quiet(self):
        from modules import briefing
        from modules.inbox import store
        item = self.timed("finished")
        store.change("sarah", "local:operator", item["id"], {"state": "done"}, by="operator")
        self.timed("someone elses secret", person="discord:7")
        self.assertEqual(self.remind("15:00"), [])
        self.assertEqual(briefing.build("sarah", at(MONDAY, "15:00")), [briefing.QUIET_DAY])

    def test_the_text_is_data(self):
        self.timed("<b>bold</b> & so\non\u2028and\x07 " + "x" * 900)
        ran = Mock(return_value=SimpleNamespace(returncode=0, stderr=""))
        with patch.object(notifications, "_deliver", _REAL_DELIVER), patch.object(notifications.subprocess, "run", ran):
            self.due(at(MONDAY, "15:00"), notifications.send_notification)
        argv = ran.call_args.args[0]
        self.assertEqual(argv[-3:-1], ["--", "Reminder"])
        self.assertTrue(argv[-1].startswith("15:00 &lt;b&gt;bold&lt;/b&gt; &amp; so on and "))
        self.assertNotIn("\n", argv[-1])
        self.assertLess(len(argv[-1]), 350)

    def test_old_files_load_and_times_follow_dates(self):
        from modules.inbox import store
        old = self.add("old shape", now=at(MONDAY, "07:00"))
        self.assertNotIn("at", old)
        change = lambda **c: store.change("sarah", "local:operator", old["id"], c, by="operator",
                                          now=at(MONDAY, "07:00"))
        self.assertEqual(change(at="9:05")["due"], MONDAY.isoformat())
        self.assertEqual(change(due="none")["at"], "")
        with self.assertRaises(store.InboxError):
            change(at="25:00")

    def test_snooze_rings_once_more(self):
        from modules.inbox import commands, store
        item = self.timed("stretch")
        self.remind("15:00")
        for how, when, day in (("30m", "15:30", MONDAY), ("2h", "17:30", MONDAY),
                               ("tomorrow", "17:30", MONDAY + timedelta(days=1))):
            changes = commands._snoozed(how, at(MONDAY, when) - timedelta(
                minutes={"30m": 30, "2h": 120, "tomorrow": 0}[how]))
            store.change("sarah", "local:operator", item["id"], changes, by="operator",
                         now=at(MONDAY, "15:00"))
            before = len(self.sent)
            self.remind(when, day)
            self.remind(when, day)
            self.assertEqual(len(self.sent) - before, 1, how)
        with self.assertRaises(store.InboxError):
            commands._snoozed("soon", at(MONDAY, "15:00"))

    def test_she_sets_a_time_and_says_when_nothing_will_ring(self):
        from modules.inbox import store, tools
        from modules.soul.identity_state.identity_state import active_character_id, active_person_id
        active_character_id.set("sarah")

        def ask(person, text, clock):
            token = active_person_id.set(person)
            try:
                return tools.add_inbox_item(text, at=clock)
            finally:
                active_person_id.reset(token)

        self.assertNotIn("ring", ask("local:operator", "tea", "16:00"))
        self.assertIn("was not changed", ask("local:operator", "tea", "17:00"))
        self.assertIn("nothing will ring", ask("discord:7", "cake", "16:00"))
        self.schedule().set_reminders("sarah", False)
        self.assertIn("Reminders are off", ask("local:operator", "soup", "16:00"))
        self.assertEqual(store.get("sarah", "local:operator", 1)["at"], "16:00")


class BuildTest(Case):
    now = at(MONDAY, "08:00")

    def build(self):
        from modules import briefing
        return briefing.build("sarah", self.now)

    def test_a_quiet_day_is_one_line(self):
        self.assertEqual(self.build(), ["Quiet day: nothing needs you and nothing is due."])
        self.assertFalse(self.schedule().path_for("sarah").exists())

    def test_what_needs_him_comes_first(self):
        late = self.fill()
        lines = self.build()
        text = "\n".join(lines)
        order = ["Needs you:", "proposal waiting for you: Run the command", "1 contradiction(s)",
                 "automatic backup is failing", "she is stopped: lunch", "model is signed out",
                 "Today:", f"overdue since {late}: #1 pay rent - next: find the form",
                 "next step: #2 fix the fan - next: order it", "Since yesterday:",
                 "her words: The fan is loud.", "simulated home (not real): Watered the plant"]
        self.assertEqual(sorted(order, key=text.index), order)
        self.assertIn("expires ", text)
        self.assertLessEqual(len(lines), 20)

    def fill(self):
        from modules import auto_backup, briefing
        from modules.memory.semantic_memory import get_semantic_store
        from modules.soul.action_proposals.action_proposals import get_action_proposal_store
        from modules.soul.reflection_log import reflection_log
        get_action_proposal_store("sarah").propose("run_command", {"command": "true"})
        facts = get_semantic_store("sarah")
        facts.add_fact("tea", "green", source_kind="user_stated")
        facts.add_fact("tea", "black", source_kind="inferred", keep_stated=True)
        operator_stop.stop("lunch")
        beat = Path(self.root) / "beat.json"
        beat.write_text(json.dumps({"character": "sarah", "model_status": "signed_out"}))
        reflection_log.get_reflection_log_store("sarah").append(
            kind=reflection_log.ENTRY_AUTONOMOUS, content="The fan is loud.")
        self.now = datetime.now()
        late = (self.now.date() - timedelta(days=2)).isoformat()
        self.add("pay rent", due=late, next_step="find the form")
        self.add("fix the fan", next_step="order it")
        for patcher in (patch.object(auto_backup, "health_state", return_value="failed"),
                        patch.object(watchdog, "DEFAULT_HEARTBEAT_PATH", str(beat)),
                        patch.object(briefing, "inner_world_enabled", return_value=True),
                        patch.object(briefing.inner_world_store, "saved",
                                     return_value={"history": [{"label": "Watered the plant"}]})):
            patcher.start()
            self.addCleanup(patcher.stop)
        return late

    def test_it_is_bounded(self):
        for number in range(40):
            self.add(f"{number} " + "long words " * 80, due=MONDAY.isoformat(), next_step="y" * 400)
        lines = self.build()
        self.assertLessEqual(len(lines), 20)
        self.assertLessEqual(len("\n".join(lines)), 1500)
        self.assertIn("  ... and 34 more", lines)
        from modules import briefing
        notice = briefing.notice("sarah", self.now)
        self.assertLessEqual(len(notice), 300)
        self.assertTrue(notice.endswith("sarah_ctl.py brief for the rest"))

    def test_a_part_that_cannot_be_read_is_named(self):
        from modules.soul.action_proposals.action_proposals import get_action_proposal_store
        self.add("anything")
        (Path(state_dir("sarah")) / "inbox.json").write_text("{")
        Path(get_action_proposal_store("sarah").storage_path).write_text("{")
        text = "\n".join(self.build())
        self.assertIn("unreadable: the inbox", text)
        self.assertIn("unreadable: proposals", text)
        self.assertEqual((Path(state_dir("sarah")) / "inbox.json").read_text(), "{")


class CommandTest(Case):
    def ctl(self, *args):
        import sarah_ctl
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()

    def test_brief_and_reminder_commands(self):
        self.assertIn("Quiet day", self.ctl("brief")[1])
        self.assertIn("daily briefing: off", self.ctl("brief", "status")[1])
        self.assertIn("08:30 on mon,tue,wed,thu,fri", self.ctl("brief", "at", "8:30", "--days", "mon-fri")[1])
        self.assertEqual(self.ctl("brief", "at", "99:00")[0], 1)
        self.assertIn("daily briefing: off", self.ctl("brief", "off")[1])
        self.assertIn("at 15:00", self.ctl("inbox", "add", "tea", "--at", "15:00")[1])
        self.assertIn("reminders are on", self.ctl("inbox", "remind", "on")[1])
        self.assertIn("due", self.ctl("inbox", "snooze", "1", "2h")[1])
        self.assertEqual(self.ctl("inbox", "snooze", "1", "later")[0], 1)
        self.assertIn("reminders: on", self.ctl("brief", "status")[1])


if __name__ == "__main__":
    unittest.main()
