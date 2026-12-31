"""Operator-made routines with a simulated clock (#154)."""
import asyncio
import json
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


class CommandLine(Base):
    def ctl(self, *words):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        import sarah_ctl
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["sarah_ctl", "routines", *words]), redirect_stdout(out), redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()

    def test_add_list_show_off_on_run_remove(self):
        code, said = self.ctl("add", "updates", "--at", "09:00", "--days", "mon-fri", "--tool", "check_machine",
                              "--args", '{"what": "updates"}', "--zone", ZONE)
        self.assertEqual(code, 0, said)
        self.assertIn("mon,tue,wed,thu,fri at 09:00", said)
        self.assertIn("next ", self.ctl("list")[1])
        for words in (("show", "updates"), ("off", "1"), ("on", "updates"), ("run", "1")):
            code, said = self.ctl(*words)
            self.assertEqual(code, 0, said)
        self.assertIsNotNone(self.row()["run_now"])
        self.assertEqual(self.ctl("remove", "1")[0], 0)
        self.assertIn("No routines", self.ctl("list")[1])
        code, said = self.ctl("add", "x", "--every", "15", "--tool", "run_command")
        self.assertEqual(code, 1, said)


class Surfaces(Base):
    def test_one_line_in_the_digest_and_buttons_in_the_panel(self):
        import sarah_ctl
        from modules import digest
        from modules.panel.actions import ACTIONS
        from modules.panel.sections import routines
        self.now = datetime.now().timestamp() - 1000
        self.add("morning")
        self.now += 1000
        it = runner.Runner("sarah", clock=lambda: self.now)
        asyncio.run(it._step())
        text = digest.build("sarah", lambda character: [])
        self.assertIn("routines: 1 ok", text)
        self.assertIn("morning: ", text)
        [shown] = routines(sarah_ctl, "sarah")["items"]
        self.assertIn("morning", json.dumps(shown))
        for verb in ("off", "run", "on"):
            done, said = ACTIONS[f"routine.{verb}"](sarah_ctl, "sarah", {"id": "1"})
            self.assertTrue(done, said)
        self.assertIsNotNone(self.row()["run_now"])
        self.assertFalse(ACTIONS["routine.off"](sarah_ctl, "sarah", {"id": "9"})[0])


class Running(Base):
    def make(self, **options):
        self.seen = {}
        return runner.Runner("sarah", options.pop("round_fn", None), clock=lambda: self.now,
                             observe=lambda character: self.seen, **options)

    def go(self, it):
        asyncio.run(it._step())

    def later(self, it, seconds):
        self.now += seconds
        self.go(it)

    def tool(self, *results):
        answers = list(results)

        async def execute(name, *, timeout_s=None, **args):
            found = answers.pop(0) if len(answers) > 1 else answers[0]
            return await found() if callable(found) else found
        patch = mock.patch.object(tasks.executor, "execute", execute)
        patch.start()
        self.addCleanup(patch.stop)

    def test_interval_run_is_kept_once_and_only_twenty(self):
        self.tool("42 updates")
        self.add(task={"kind": "tool", "tool": "check_machine", "args": {"what": "updates"}}, notify=True)
        it = self.make()
        self.later(it, 14 * 60)
        self.assertEqual(self.runs(), [])
        self.later(it, 60)
        self.later(it, 5)
        [run] = self.runs()
        self.assertEqual((run["outcome"], run["result"], run["tries"]), ("ok", "42 updates", 1))
        self.assertEqual(self.sent, [("Routine: r", "ok: 42 updates")])
        for _ in range(25):
            self.later(it, 900)
        self.assertEqual(len(self.runs()), 20)

    def test_a_comparison_speaks_only_when_it_does_not_hold(self):
        self.tool('{"count": 0}', '{"count": 3}')
        self.add(task={"kind": "tool", "tool": "list_images", "want": "below", "value": 1, "path": "count"},
                 notify=True)
        it = self.make()
        self.later(it, 900)
        self.assertEqual((self.sent, self.runs()[0]["quiet"]), ([], True))
        self.later(it, 900)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("did not meet", self.runs()[1]["result"])

    def test_retries_pause_longer_and_end(self):
        self.tool("Error: no")
        self.add(task={"kind": "tool", "tool": "list_images"}, retries=2, trigger=triggers.every(60))
        it = self.make()
        self.later(it, 3600)
        self.later(it, 29)
        self.assertEqual(self.row()["pending"]["tries"], 1)
        self.later(it, 1)
        self.later(it, 59)
        self.assertEqual(self.row()["pending"]["tries"], 2)
        self.later(it, 1)
        [run] = self.runs()
        self.assertEqual((run["outcome"], run["tries"]), ("failed", 3))

    def test_no_try_after_the_deadline(self):
        self.tool("Error: no")
        self.add(task={"kind": "tool", "tool": "list_images"}, retries=5, deadline_min=1,
                 trigger=triggers.every(60))
        it = self.make()
        self.later(it, 3600)
        self.later(it, 30)
        self.assertEqual([(r["outcome"], r["tries"]) for r in self.runs()], [("failed", 2)])

    def test_missed_while_off_runs_once_inside_the_deadline_else_is_noted(self):
        self.add("late", triggers.daily("09:00"))
        self.add("soon", triggers.daily("11:30"))
        self.now = at("2026-06-03T12:00")
        it = self.make()
        self.go(it)
        self.go(it)
        self.assertEqual([r["outcome"] for r in self.runs("late")], ["missed"])
        self.assertIn("3 time(s)", self.runs("late")[0]["result"])
        self.assertEqual([r["outcome"] for r in self.runs("soon")], ["missed", "ok"])

    def test_the_run_limit_ends_a_run_and_the_tool_is_left_alone(self):
        release = []

        async def slow():
            await release[0].wait()
            return "done"

        self.tool(slow)
        self.add(task={"kind": "tool", "tool": "list_images"}, retries=0, max_runtime_s=1)

        async def main():
            release.append(asyncio.Event())
            it = self.make()
            self.now += 900
            await asyncio.wait_for(it._step(), 5)
            self.assertEqual(it._guard.running, ["list_images"])
            self.now += 900
            await it._step()  # not beside a tool that is still going
            self.assertIsNone(self.row()["pending"])
            release[0].set()
        asyncio.run(main())
        self.assertIn("its limit", self.runs()[0]["result"])

    def test_a_crash_is_noted_and_the_time_is_not_run_again(self):
        self.add()
        self.now += 900
        job, _ = runner.claim("sarah", self.now)
        self.assertTrue(job["pending"]["running"])
        it = self.make()
        self.later(it, 30)
        self.assertEqual([r["outcome"] for r in self.runs()], ["interrupted"])

    def test_a_run_whose_end_could_not_be_saved_is_not_run_again(self):
        self.add()
        it = self.make()
        with mock.patch.object(runner, "finish", side_effect=OSError):
            self.now += 900
            asyncio.run(it.step())
        self.later(it, 60)
        self.assertEqual([r["outcome"] for r in self.runs()], ["interrupted"])

    def test_stopping_one_leaves_the_others_and_lasts(self):
        self.add("a")
        self.add("b")
        store.set_on("sarah", "a", False, self.now)
        it = self.make()
        self.later(it, 900)
        self.assertEqual((len(self.runs("a")), len(self.runs("b"))), (0, 1))
        self.later(self.make(), 900)
        self.assertEqual(self.runs("a"), [])
        store.set_on("sarah", "a", True, self.now)
        self.later(it, 900)
        self.assertEqual([r["outcome"] for r in self.runs("a")], ["ok"])

    def test_turning_one_off_ends_its_run(self):
        async def stop_then_wait():
            store.set_on("sarah", "r", False, self.now)
            await asyncio.sleep(3)

        self.tool(stop_then_wait)
        self.add(task={"kind": "tool", "tool": "list_images"})
        self.later(self.make(), 900)
        self.assertEqual([r["outcome"] for r in self.runs()], ["stopped"])

    def test_the_operator_stop_and_quiet_time_hold_all(self):
        self.add()
        it = self.make()
        operator_stop.stop("test")
        self.later(it, 900)
        self.assertEqual((self.runs(), self.row()["pending"]), ([], None))
        operator_stop.resume()
        with mock.patch("modules.quiet_hours.quiet", return_value="focus"):
            self.later(it, 5)
        self.assertEqual(self.runs(), [])
        self.later(it, 5)
        self.assertEqual([r["outcome"] for r in self.runs()], ["ok"])

    def test_an_event_fires_when_it_appears_not_while_it_stays(self):
        self.add(trigger=triggers.event("service-failed"))
        it = self.make()
        self.seen = {"service-failed": {}}
        self.go(it)
        self.seen = {"service-failed": {"x.service": {}}}
        self.later(it, 60)
        self.later(it, 60)
        self.assertEqual(len(self.runs()), 1)

    def test_run_now_works_for_one_that_is_off(self):
        self.add()
        store.set_on("sarah", 1, False, self.now)
        store.request_run("sarah", 1, self.now)
        self.go(self.make())
        self.assertEqual([r["outcome"] for r in self.runs()], ["ok"])

    def test_a_goal_round_goes_to_the_daemon_and_waits_when_it_thinks(self):
        from modules.soul.goals.goals import get_goal_store
        goal = get_goal_store("sarah").create_goal("Water the plants", person_id=None)
        answers = [tasks.Busy(), {"result": f"round on {goal}"}]

        async def round_fn(goal_id):
            found = answers.pop(0)
            if isinstance(found, Exception):
                raise found
            return found

        self.add(task={"kind": "goal", "goal": goal})
        self.assertRaises(ValueError, self.add, "n", task={"kind": "goal", "goal": "goal-none"})
        it = self.make(round_fn=round_fn)
        self.later(it, 900)
        self.assertEqual((self.runs(), self.row()["pending"]["tries"]), ([], 0))
        self.later(it, 30)
        self.assertEqual(self.runs()[0]["result"], f"round on {goal}")


class Round(Base):
    def test_the_machine_thinks_about_exactly_that_goal(self):
        from mainAgent import SarahStateMachine
        from modules.reflection import ReflectionScheduler
        from modules.soul.goals.commitment import forced_goal
        from modules.soul.goals.goals import get_goal_store
        goals = get_goal_store("sarah")
        first = goals.create_goal("first", priority=5)
        second = goals.create_goal("second", priority=1)
        for goal in (first, second):
            goals.activate_goal(goal)
        self.assertEqual(forced_goal("sarah", goal_id=second)["selected"]["goal_id"], second)
        self.assertIsNone(forced_goal("sarah", goal_id="goal-none")["selected"])
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent, asked = None, []

        async def reflect(goal_id):
            asked.append(goal_id)
            machine._tools_run = ["get_system_info"]
            return True

        async def nothing():
            return None

        async def main():
            machine._do_reflection = reflect
            machine.reflection_scheduler = ReflectionScheduler(nothing, nothing)
            return await machine.round_on(second)

        self.assertIn("get_system_info", asyncio.run(main())["result"])
        self.assertEqual(asked, [second])


if __name__ == "__main__":
    unittest.main()
