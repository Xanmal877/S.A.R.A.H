import ast
import asyncio
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import functools
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

import sarah_ctl
from agents import baseAgent
from agents.sarah import SarahAgent
from modules import backup, context, operator_stop, restore_drill
from modules.inner_world import daemon, store
from modules.inner_world.home import HOME_PATH, HomeError, load_home
from modules.inner_world.life import InnerLife
from modules.soul.experience.outcome_interpreter import interpret_outcome
from modules.soul.persistence import save_mental_state
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry

try:
    from modules.soul import personality_growth as growth
except ImportError:  # lets the restart test run, and fail, on code without growth
    growth = None

ROOT = Path(__file__).resolve().parents[1]
TRAITS = ("energy", "mind", "nature", "tactics", "identity")
BASELINE = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}
NOON = datetime(2027, 1, 1, 12, tzinfo=timezone.utc).astimezone()


def proposal(number, status="executed", verification="confirmed", tool="write_file"):
    return {"id": f"p{number}", "character_id": "sarah", "status": status, "tool": tool,
            "verification": verification, "outcome_recorded_at": NOON.isoformat(),
            "args": {"secret": "SECRET-ARGUMENT"}, "outcome": "SECRET-OUTPUT"}


def traits_of(agent):
    person, mbti = agent.personalityModule, agent.soul.mental_state.mbti
    return ({name: getattr(person, name) for name in TRAITS},
            {name: getattr(mbti, name) for name in TRAITS})


class Case(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = folder / ".sarah"
        self.enterContext(patch.dict(os.environ, {"HOME": str(folder), "SARAH_STATE_DIR": str(self.root)}))

    def live(self, trait="mind", sign=1, times=1, day=0, source="home:test"):
        for _ in range(times):
            growth.experience("sarah", {trait: sign}, "test", source, now=NOON + timedelta(days=day))

    def shift(self, trait="mind"):
        return growth.read("sarah")["shifts"].get(trait, 0.0)

    def write(self, **data):
        path = growth.path_of("sarah")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "frozen": False, "shifts": {}, "history": [], **data}))
        return path

    def ctl(self, *arguments):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "personality", *arguments]), \
                redirect_stdout(out), redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()


class Restart(Case):
    def test_a_trait_changed_by_experience_survives_a_restart(self):
        agent = SarahAgent()
        interpret_outcome(proposal(1), character_id="sarah")
        save_mental_state(agent.soul.mental_state, "sarah")
        again = SarahAgent()
        self.assertGreater(again.personalityModule.identity, BASELINE["identity"])
        self.assertGreater(again.soul.mental_state.mbti.identity, BASELINE["identity"])


class Limits(Case):
    def test_one_step_is_small_and_a_day_is_capped_per_trait(self):
        self.live()
        self.assertEqual(self.shift(), growth.STEP)
        self.live(times=80)
        self.assertAlmostEqual(self.shift(), growth.DAILY_LIMIT)
        self.live("energy", -1)
        self.assertEqual(self.shift("energy"), -growth.STEP)
        self.live(sign=-1)
        self.assertAlmostEqual(self.shift(), growth.DAILY_LIMIT)
        self.live(day=1)
        self.assertGreater(self.shift(), growth.DAILY_LIMIT)

    def test_steps_shrink_towards_the_limit_and_come_back_whole(self):
        self.write(shifts={"mind": 4.0})
        self.live()
        self.assertAlmostEqual(self.shift(), 4.0 + growth.STEP * 0.2)
        self.live(sign=-1)
        self.assertAlmostEqual(self.shift(), 4.0 + growth.STEP * 0.2 - growth.STEP)

    def test_no_number_of_days_passes_the_total_limit(self):
        for sign in (1, -1):
            self.write(shifts={"mind": sign * 4.999})
            for day in range(40):
                self.live(sign=sign, times=12, day=day)
            self.assertLessEqual(abs(self.shift()), growth.TOTAL_LIMIT)
        self.write(shifts={"mind": 5.0})
        before = growth.path_of("sarah").read_bytes()
        self.live()
        self.assertEqual(growth.path_of("sarah").read_bytes(), before)

    def test_the_effective_trait_stays_between_0_and_100(self):
        self.write(shifts={"mind": 5.0, "identity": -5.0})
        agent = SarahAgent()
        agent.personality_baseline = {**agent.personality_baseline, "mind": 98, "identity": 2}
        agent.personality_shifts = {}
        growth.apply(agent)
        self.assertEqual((agent.personalityModule.mind, agent.soul.mental_state.mbti.identity), (100, 0))

    def test_unknown_traits_and_sizes_are_ignored(self):
        growth.experience("sarah", {"luck": 1, "mind": 40, "energy": 0}, "test", "x")
        self.assertFalse(growth.path_of("sarah").exists())

    def test_frozen_or_stopped_writes_nothing(self):
        growth.set_frozen("sarah", True)
        before = growth.path_of("sarah").read_bytes()
        self.live()
        self.assertEqual(growth.path_of("sarah").read_bytes(), before)
        growth.set_frozen("sarah", False)
        operator_stop.stop("test")
        before = growth.path_of("sarah").read_bytes()
        self.live()
        self.assertEqual(growth.path_of("sarah").read_bytes(), before)
        operator_stop.resume()
        self.live()
        self.assertEqual(self.shift(), growth.STEP)

    def test_the_file_is_private_and_history_bounded(self):
        for day in range(60):
            self.live(times=10, day=day, sign=1 if day % 2 else -1)
        self.assertEqual(len(growth.read("sarah")["history"]), growth.HISTORY_LIMIT)
        self.assertEqual(growth.path_of("sarah").stat().st_mode & 0o777, 0o600)

    def test_writers_side_by_side_lose_nothing(self):
        workers = [threading.Thread(target=self.live, args=(trait,), kwargs={"times": 5})
                   for trait in TRAITS]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(10)
        self.assertEqual(len(growth.read("sarah")["history"]), 25)


class Applying(Case):
    def test_without_a_file_every_number_is_what_setup_sets(self):
        agent = SarahAgent()
        person, mbti = traits_of(agent)
        self.assertEqual(json.dumps(person), json.dumps(BASELINE))
        self.assertEqual(json.dumps(mbti), json.dumps(BASELINE))
        self.assertEqual((mbti["mind"], agent.soul.mental_state.mbti.confidence,
                          agent.soul.mental_state.mbti.risk_tolerance,
                          agent.personalityModule.personalityType), (90, 0.8, 0.55, "ENFJ-A"))
        self.assertFalse(growth.path_of("sarah").parent.joinpath("personality_growth.json.lock").exists())
        self.assertIn("E70 N90 F60 P30", agent.soul.mental_state.get_summary())
        self.assertNotIn("Personality shift", context.assemble_character_context(agent))

    def test_derived_numbers_follow_and_go_back(self):
        agent = SarahAgent()
        self.write(shifts={"identity": 0.2})
        growth.apply(agent)
        self.assertEqual(traits_of(agent)[0], traits_of(agent)[1])
        self.assertAlmostEqual(agent.soul.mental_state.mbti.confidence, 0.802, places=3)
        self.assertAlmostEqual(agent.personalityModule.riskTolerance, 0.551, places=3)
        growth.reset("sarah")
        growth.apply(agent)
        self.assertEqual(traits_of(agent), (BASELINE, BASELINE))

    def test_context_shows_whole_numbers_and_one_bounded_line(self):
        self.write(shifts={"mind": -0.6, "identity": 0.09})
        text = context.assemble_character_context(SarahAgent())
        self.assertIn("N89 ", text)
        line = next(row for row in text.splitlines() if row.startswith("Personality shift"))
        self.assertIn("from your own experiences", line)
        self.assertIn("mind -0.6", line)
        self.assertNotIn("identity", line)
        self.write(shifts={trait: -5.0 for trait in TRAITS})
        self.assertLessEqual(len(growth.summary("sarah")), 200)

    def test_the_daemon_takes_up_other_processes_changes_when_it_saves(self):
        agent = SarahAgent()
        agent.stateMachine.StateMachineLogic = AsyncMock()
        agent.watchdog = Mock()
        self.live(times=4)
        with patch.object(baseAgent, "MENTAL_STATE_SAVE_INTERVAL_S", 1), \
                patch.object(baseAgent, "probe_tool_dispatch", AsyncMock(return_value="ok")), \
                patch.object(baseAgent.asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError)), \
                self.assertRaises(asyncio.CancelledError):
            asyncio.run(baseAgent._tick_loop(agent, Mock(status={})))
        self.assertGreater(agent.soul.mental_state.mbti.mind, 90)


class Damage(Case):
    def test_an_unreadable_file_is_set_aside_and_she_is_at_baseline(self):
        for text in ("{broken", "[]", '{"version": 99}', "[" * 100_000):
            with self.subTest(text=text[:20]):
                path = growth.path_of("sarah")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                with self.assertLogs("PersonalityGrowth", "WARNING"):
                    self.assertEqual(traits_of(SarahAgent())[0], BASELINE)
                aside = list(path.parent.glob("personality_growth.json.unreadable-*"))
                self.assertEqual([p.read_text() for p in aside], [text])
                aside[0].unlink()
                self.live()
                self.assertEqual(self.shift(), 0.0)
                self.assertIn(", frozen", self.ctl()[1])
                self.assertIn("unreadable", self.ctl()[1])
                growth.set_frozen("sarah", False)
                self.live()
                self.assertEqual(self.shift(), growth.STEP)

    def test_bad_values_are_dropped_or_clamped(self):
        self.write(shifts={"mind": 1e308, "energy": float("nan"), "luck": 3, "nature": "4",
                           "tactics": -10 ** 400, "identity": True},
                   history=[1, {"id": "x"}])
        data = growth.read("sarah")
        self.assertEqual((data["shifts"], data["history"]), ({"mind": 5.0, "tactics": -5.0}, []))

    def test_a_failure_is_logged_once_and_never_raised(self):
        growth._warned.clear()
        with patch.object(growth, "locked_json", side_effect=OSError("disk")), \
                self.assertLogs("PersonalityGrowth", "WARNING") as logs:
            self.live(times=3)
        self.assertEqual(len(logs.records), 1)


class Operator(Case):
    def test_undo_reverses_one_change_once(self):
        self.live(times=3)
        self.assertIsNone(growth.undo("sarah", 2))
        self.assertAlmostEqual(self.shift(), 2 * growth.STEP, places=2)
        self.assertIn("already", growth.undo("sarah", 2))
        self.assertIn("no change", growth.undo("sarah", 99))
        self.assertEqual([row["undone"] for row in growth.read("sarah")["history"]], [False, True, False])

    def test_reset_keeps_history_and_cleared_changes_cannot_be_undone(self):
        self.live(times=3)
        growth.reset("sarah")
        self.assertEqual(growth.read("sarah")["shifts"], {})
        self.assertEqual(len(growth.read("sarah")["history"]), 4)
        self.assertIn("reset", growth.undo("sarah", 1))
        self.assertEqual(growth.read("sarah")["shifts"], {})

    def test_the_command(self):
        self.live(times=12)
        code, out = self.ctl()
        self.assertEqual(code, 0, out)
        for part in ("not frozen", "baseline 90", "shift +0.12", "current 90.12", "0.01 a step",
                     "0.5 a day", "5.0 in all", '"test"'):
            self.assertIn(part, out)
        self.assertEqual(sum(line.strip().split()[0].isdigit() for line in out.splitlines()), 10)
        self.assertEqual(self.ctl("undo", "1")[0], 0)
        self.assertEqual(self.ctl("undo", "1")[0], 1)
        self.assertEqual(self.ctl("undo")[0], 1)
        self.assertEqual(self.ctl("freeze")[0], 0)
        self.assertIn(", frozen", self.ctl()[1])
        self.assertEqual(self.ctl("unfreeze")[0], 0)
        before = growth.path_of("sarah").read_bytes()
        self.assertIn("--yes", self.ctl("reset")[1])
        self.assertEqual(growth.path_of("sarah").read_bytes(), before)
        self.assertEqual(self.ctl("reset", "--yes")[0], 0)
        self.assertEqual(self.shift(), 0.0)

    def test_the_restore_drill_counts_it(self):
        self.live(times=3)
        passed, out = restore_drill.run(backup.create_backup())
        self.assertTrue(passed, out)
        self.assertIn("sarah personality growth: 3", out)
        growth.path_of("sarah").write_text("{broken")
        passed, out = restore_drill.run(backup.create_backup(self.root.parent / "second"))
        self.assertFalse(passed)
        self.assertIn("sarah personality growth: FAILED", out)


class Sources(Case):
    def test_only_checked_successes_and_real_failures_count(self):
        cases = (("executed", "confirmed", growth.STEP), ("executed", "contradicted", -growth.STEP),
                 ("failed", None, -growth.STEP), ("executed", None, 0.0), ("rejected", None, 0.0),
                 ("approved", "confirmed", 0.0))
        for number, (status, verification, expected) in enumerate(cases):
            with self.subTest(status=status, verification=verification):
                growth.path_of("sarah").unlink(missing_ok=True)
                interpret_outcome(proposal(number, status, verification), character_id="sarah")
                self.assertAlmostEqual(self.shift("identity"), expected)

    def test_one_proposal_counts_once_and_the_reason_holds_no_content(self):
        for _ in range(3):
            interpret_outcome(proposal(7), character_id="sarah")
        rows = growth.read("sarah")["history"]
        self.assertEqual([row["why"] for row in rows], ["An approved write_file run was confirmed by a check."])
        self.assertNotIn("SECRET", growth.path_of("sarah").read_text())

    def finish(self, agent, action, succeeded):
        baseAgent._home_outcome(agent, load_home()["actions"][action], {"succeeded": succeeded})

    def test_the_home_shapes_only_what_succeeded(self):
        agent = SarahAgent()
        self.finish(agent, "read_book", False)
        for action in ("make_tea", "nap", "watch_weather"):
            self.finish(agent, action, True)
        self.assertFalse(growth.path_of("sarah").exists())
        self.finish(agent, "read_book", True)
        self.finish(agent, "build_clock", True)
        self.assertEqual(growth.read("sarah")["shifts"], {"mind": growth.STEP, "tactics": -growth.STEP})
        self.assertEqual((agent.personalityModule.mind, agent.soul.mental_state.mbti.tactics),
                         (90 + growth.STEP, 30 - growth.STEP))

    def test_the_live_world_reports_what_she_finished(self):
        seen, now = [], [0.0]
        world = daemon.LiveWorld("sarah", load_home(), clock=lambda: now[0],
                                 on_outcome=lambda action, outcome: seen.append(action["id"]))
        state_of_mind = SarahAgent().soul.mental_state
        for _ in range(8000):
            now[0] += 1
            state_of_mind.tick(0.1)
            world.tick(state_of_mind)
        self.assertEqual(seen, [row["action"] for row in world.life.state["history"]])
        self.assertTrue(seen)

    def test_home_validation(self):
        path = self.root.parent / "home.json"
        for bad in ({"luck": 1}, {"mind": 2}, {"mind": True}, {"mind": 0.5}, []):
            with self.subTest(bad=bad):
                data = json.loads(HOME_PATH.read_text())
                data["objects"][0]["actions"][0]["shapes"] = bad
                path.write_text(json.dumps(data))
                with self.assertRaises(HomeError):
                    load_home(path)


class NoModelPath(unittest.TestCase):
    ALLOWED = {"agents/baseAgent.py", "modules/context.py", "modules/restore_drill.py", "sarah_ctl.py",
               "modules/soul/experience/outcome_interpreter.py"}

    def test_only_the_runtime_and_operator_reach_the_store(self):
        users = set()
        for path in ROOT.rglob("*.py"):
            name = path.relative_to(ROOT).as_posix()
            if name.startswith(("tests/", ".")) or name == "modules/soul/personality_growth.py":
                continue
            if "personality_growth" in path.read_text(encoding="utf-8", errors="replace"):
                users.add(name)
        self.assertEqual(users, self.ALLOWED)
        context_calls = {node.attr for node in ast.walk(ast.parse((ROOT / "modules/context.py").read_text()))
                         if isinstance(node, ast.Attribute)
                         and getattr(node.value, "id", None) == "personality_growth"}
        self.assertEqual(context_calls, {"summary"})

    def test_no_registered_tool_is_part_of_it(self):
        register_all_tools()
        for name, tool in registry._tools.items():
            with self.subTest(name):
                func = tool["func"] if isinstance(tool, dict) else tool.func
                self.assertNotIn("personality", name)
                self.assertNotEqual(func.__module__, growth.__name__)


class SimClock(datetime):
    moment = NOON

    @classmethod
    def now(cls, tz=None):
        return cls.moment


class SixtyDays(Case):
    DAYS, STEP_S, MARKS = 60, 60, (1, 7, 14, 30, 60)

    def lived(self, frozen):
        growth.path_of("sarah").unlink(missing_ok=True)
        growth.set_frozen("sarah", frozen)
        agent, home, done = SarahAgent(), load_home(), Counter()

        def finished(action, outcome):
            done[action["id"]] += 1
            baseAgent._home_outcome(agent, action, outcome)

        # The walls never move; remembering the paths keeps 120 simulated days quick.
        home["world"].path_to = functools.cache(home["world"].path_to)
        state = store.initial_state(home)
        state["seed"] = 7
        return agent, InnerLife(home, state, on_outcome=finished), done

    def sixty_days(self, frozen):
        agent, life, done = self.lived(frozen)
        mind, table, before = agent.soul.mental_state, {}, {}
        midnight = datetime(2027, 1, 1).astimezone()
        for day in range(1, self.DAYS + 1):
            for tick in range(86400 // self.STEP_S):
                SimClock.moment = midnight + timedelta(days=day - 1, seconds=tick * self.STEP_S)
                mind.tick(self.STEP_S * 0.1)
                life.tick(self.STEP_S, mind)
            after = growth.read("sarah")["shifts"]
            for trait in TRAITS:
                self.assertLessEqual(abs(after.get(trait, 0.0)), growth.TOTAL_LIMIT)
                self.assertLessEqual(abs(after.get(trait, 0.0) - before.get(trait, 0.0)),
                                     growth.DAILY_LIMIT + 1e-6)
            before = after
            if day in self.MARKS:
                table[day] = after
        total = sum(done.values())
        return table, {action: 100 * count / total for action, count in done.items()}

    def test_growth_stays_small_and_so_does_its_effect_on_her_days(self):
        with patch.object(growth, "datetime", SimClock):
            table, grown = self.sixty_days(frozen=False)
            still, plain = self.sixty_days(frozen=True)
        self.assertEqual(still[self.DAYS], {})
        print("\ntrait     " + "".join(f"{'day ' + str(day):>9}" for day in self.MARKS))
        for trait in TRAITS:
            print(f"{trait:10}" + "".join(f"{table[day].get(trait, 0.0):+9.3f}" for day in self.MARKS))
        print(f"{'action':14} with growth  without")
        for action in sorted(set(grown) | set(plain)):
            print(f"{action:14} {grown.get(action, 0):10.1f}% {plain.get(action, 0):7.1f}%")
            self.assertLessEqual(abs(grown.get(action, 0) - plain.get(action, 0)), 10, action)
        self.assertTrue(table[self.DAYS])


if __name__ == "__main__":
    unittest.main()
