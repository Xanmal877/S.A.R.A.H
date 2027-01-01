import ast
from contextlib import redirect_stderr, redirect_stdout
import functools
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import sarah_ctl
from agents import baseAgent
from modules import backup, context, operator_stop, restore_drill
from modules.hive import config as hive_config
from modules.inner_world import daemon, report, store
from modules.inner_world.choice import chosen, rank_actions
from modules.inner_world.home import HOME_PATH, HomeError, load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.world import current_facts, weather_at
from modules.soul.mental_state.mental_state import MentalState

ROOT = Path(__file__).resolve().parents[1]
ON = {"inner_world": {"enabled": True}}
SARAH = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}
NEUTRAL = {name: 50 for name in SARAH}
CALM = {"hunger": 0.05, "thirst": 0.05, "fatigue": 0.2, "boredom": 0.0, "loneliness": 0.0}


def mind(traits=SARAH, needs=CALM):
    result = MentalState()
    for name, value in traits.items():
        setattr(result.mbti, name, value)
    result.startup(False, {"needs": dict(needs)})
    return result


def ranking(home, state_of_mind, **changes):
    state = store.initial_state(home)
    arguments = {"position": home["start"], "objects": state["objects"], "facts": {},
                 "last_done": {}, "now": 0.0, **changes}
    return rank_actions(home, needs=state_of_mind.needs.to_dict(), drives=state_of_mind.drives.to_dict(),
                        traits=state_of_mind.mbti.to_dict(), **arguments)


def live(life, state_of_mind, seconds, step=1):
    for _ in range(int(seconds / step)):
        state_of_mind.tick(step * 0.1)
        life.tick(step, state_of_mind)


class Case(unittest.TestCase):
    config = ON

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = folder / ".sarah"
        self.enterContext(patch.dict(os.environ, {"HOME": str(folder), "SARAH_STATE_DIR": str(self.root)}))
        self.enterContext(patch.object(hive_config, "load_config", lambda: dict(self.config)))
        self.home = load_home()
        self.now = 0.0

    def world(self):
        return daemon.LiveWorld("sarah", load_home(), clock=lambda: self.now)

    def run_world(self, world, state_of_mind, seconds):
        for _ in range(seconds):
            self.now += 1
            state_of_mind.tick(0.1)
            world.tick(state_of_mind)

    def busy_world(self):
        world, state_of_mind = self.world(), mind()
        while not (world.life.state["activity"] and world.life.state["activity"]["phase"] == "doing"):
            self.run_world(world, state_of_mind, 1)
        self.run_world(world, state_of_mind, 20)
        world.save()
        return world, state_of_mind

    def write_state(self, text):
        path = store.state_path("sarah")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path


class Choosing(Case):
    def test_same_state_and_data_give_the_same_ranking(self):
        needs = dict(CALM, boredom=0.6, loneliness=0.4)
        self.assertEqual(ranking(self.home, mind(needs=needs)), ranking(load_home(), mind(needs=needs)))
        self.assertEqual(weather_at(self.home, 7, 12345), weather_at(load_home(), 7, 12345))

    def test_every_drive_can_win_when_its_needs_are_high(self):
        cases = {"explore": (SARAH, {"boredom": 1.0}), "rest": (NEUTRAL, {"fatigue": 1.0, "exhaustion": 1.0}),
                 "social": (NEUTRAL, {"loneliness": 1.0}), "focus": (NEUTRAL, {"boredom": 1.0})}
        for drive, (traits, needs) in cases.items():
            with self.subTest(drive=drive):
                self.assertEqual(chosen(ranking(self.home, mind(traits, {**CALM, **needs})))["drive"], drive)

    def test_personality_changes_the_choice(self):
        needs = {**CALM, "boredom": 0.5, "loneliness": 0.5}
        other = {"energy": 30, "mind": 20, "nature": 40, "tactics": 80, "identity": 30}
        self.assertNotEqual(chosen(ranking(self.home, mind(SARAH, needs)))["id"],
                            chosen(ranking(self.home, mind(other, needs)))["id"])

    def test_she_stays_put_when_nothing_calls(self):
        quiet = {name: 0.0 for name in CALM}
        self.assertIsNone(chosen(ranking(self.home, mind(NEUTRAL, {**quiet, "fatigue": 0.4}))))

    def test_the_stars_are_only_for_the_night(self):
        bored = mind(needs={**CALM, "boredom": 1.0})
        for hour, open_to_her in ((20, True), (23, True), (5, True), (6, False), (12, False), (19, False)):
            with self.subTest(hour=hour):
                now = (hour * 3600 - self.home["clock_start"]) % 86400
                row = next(r for r in ranking(self.home, bored, now=now) if r["id"] == "stargaze")
                self.assertEqual(row["blocked"] is None, open_to_her)

    def test_knowledge_blocks_until_it_is_out_of_date(self):
        facts = {"sky": {"value": "covered", "at": 0.0}}
        bored = mind(needs={**CALM, "boredom": 1.0})
        fresh = {row["id"]: row for row in ranking(self.home, bored, facts=facts, now=10.0)}
        stale = {row["id"]: row for row in ranking(self.home, bored, facts=facts, now=4000.0)}
        self.assertIn("covered", fresh["stargaze"]["blocked"])
        self.assertIsNone(stale["stargaze"]["blocked"])
        self.assertEqual(current_facts(self.home, facts, 4000.0), {})


class Living(Case):
    def outcome_of_stargazing(self, wanted):
        seed = next(s for s in range(100) if (weather_at(self.home, s, 900) == "clear") is wanted)
        state = store.initial_state(self.home)
        state.update(seed=seed, position=[8, 0], activity={
            "action": "stargaze", "phase": "doing", "walked": 0.0, "progress": 0.0, "started": 0.0,
            "reason": "test", "numbers": {}})
        state_of_mind = mind(needs={**CALM, "boredom": 0.8})
        InnerLife(self.home, state).tick(900, state_of_mind)
        return state, state_of_mind.needs.boredom

    def test_the_world_decides_what_she_finds(self):
        state, boredom = self.outcome_of_stargazing(True)
        self.assertEqual((state["history"][-1]["succeeded"], state["objects"]["telescope"]["nights"]), (True, 1))
        self.assertLess(boredom, 0.8)
        state, boredom = self.outcome_of_stargazing(False)
        self.assertEqual((state["history"][-1]["succeeded"], state["facts"]["sky"]["value"]), (False, "covered"))
        self.assertEqual(boredom, 0.8)
        self.assertNotIn("stargaze", state["last_done"])

    def test_two_weeks_stay_varied_in_range_and_partly_idle(self):
        # The walls never move; remembering the paths keeps two simulated weeks quick.
        self.home["world"].path_to = functools.cache(self.home["world"].path_to)
        state_of_mind, life = mind(), InnerLife(self.home, store.initial_state(self.home))
        done, idle, seen = [], 0, 0.0
        ticks = 14 * 8640
        for _ in range(ticks):
            live(life, state_of_mind, 10, step=10)
            idle += life.state["activity"] is None
            history = life.state["history"]
            if history and history[-1]["at"] > seen:
                seen = history[-1]["at"]
                done.append(history[-1]["action"])
            values = state_of_mind.needs.to_dict().values()
            self.assertTrue(all(0.0 <= value <= 1.0 for value in values))
        self.assertGreater(len(done), 100)
        self.assertLessEqual(max(done.count(a) for a in set(done)), len(done) / 2)
        self.assertGreaterEqual(len(set(done)), 8)
        self.assertGreater(idle, ticks / 10)
        self.assertEqual(len(life.state["history"]), 200)


class Daemon(Case):
    def test_restart_mid_action_resumes_at_the_saved_progress(self):
        world, _ = self.busy_world()
        again = self.world()
        self.assertEqual(again.life.state["activity"], world.life.state["activity"])
        self.assertEqual(again.life.state["world_seconds"], world.life.state["world_seconds"])
        self.assertEqual(store.state_path("sarah").stat().st_mode & 0o777, 0o600)

    def test_pause_and_operator_stop_hold_without_catch_up(self):
        world, state_of_mind = self.busy_world()
        holds = {"pause": (lambda: store.set_paused("sarah", True), lambda: store.set_paused("sarah", False)),
                 "stop": (lambda: operator_stop.stop("test"), operator_stop.resume)}
        for name, (hold, release) in holds.items():
            with self.subTest(name):
                hold()
                before = world.life.state["activity"]["progress"]
                self.run_world(world, state_of_mind, 100)
                world.save()
                self.assertEqual(world.life.state["activity"]["progress"], before)
                release()
                self.run_world(world, state_of_mind, 3)
                self.assertEqual(world.life.state["activity"]["progress"], before + 2)

    def test_saving_keeps_the_operators_pause(self):
        world, _ = self.busy_world()
        store.set_paused("sarah", True)
        world.save()
        self.assertTrue(store.saved("sarah")["paused"])
        self.assertEqual(store.saved("sarah")["activity"], world.life.state["activity"])

    def test_a_long_stall_is_not_lived_through(self):
        world, state_of_mind = self.busy_world()
        before = world.life.state["world_seconds"]
        self.now += 100_000
        world.tick(state_of_mind)
        self.assertEqual(world.life.state["world_seconds"], before + daemon.MAX_STEP_SECONDS)

    def test_an_error_disables_it_once_and_never_leaves_the_tick(self):
        world, state_of_mind = self.busy_world()
        with patch.object(world.life, "tick", side_effect=RuntimeError("boom")), \
                self.assertLogs("inner_world", "WARNING") as logs:
            self.run_world(world, state_of_mind, 3)
            world.save()
        self.assertEqual(len(logs.records), 1)

    def test_the_tick_body_drives_it(self):
        ticked = []
        agent = type("Agent", (), {})()
        agent.character = type("C", (), {"Regeneration": lambda self, d: None})()
        agent.soul = type("S", (), {"mental_state": mind()})()
        agent.inner_world = type("W", (), {"tick": lambda self, m: ticked.append(m)})()
        import asyncio
        asyncio.run(baseAgent._tick_body(agent))
        self.assertEqual(ticked, [agent.soul.mental_state])


class Damage(Case):
    def test_an_unreadable_file_is_set_aside_and_she_starts_fresh(self):
        for text in ("{broken", "[]", '{"version": 99}', "[" * 100_000):
            with self.subTest(text=text[:20]):
                path = self.write_state(text)
                with self.assertLogs("inner_world", "WARNING"):
                    world = self.world()
                self.assertEqual(world.life.state["history"], [])
                aside = list(path.parent.glob("inner_world.json.unreadable-*"))
                self.assertEqual([p.read_text() for p in aside], [text])
                aside[0].unlink()

    def test_wrong_values_and_removed_objects_do_not_crash(self):
        bad = {"version": 1, "world_seconds": 1e308, "seed": "x", "paused": "yes", "position": [4, 0],
               "objects": {"kettle": {"cups": "many"}, "gone": {"a": 1}}, "facts": {"sky": 5, "gone": {}},
               "history": [1, {"at": "x"}], "last_done": {"gone": 1, "nap": "x"},
               "activity": {"action": "gone", "phase": "doing"}, "decision": [], "next_decision": float("nan")}
        for raw in (bad, {key: [] for key in bad} | {"version": 1}):
            with self.subTest(raw=str(raw)[:40]):
                self.write_state(json.dumps(raw))
                world = self.world()
                self.run_world(world, mind(), 5)
                self.assertFalse(world.broken)
                self.assertEqual(world.life.state["objects"], self.home["state"])
                self.assertEqual((world.life.state["facts"], world.life.state["last_done"]), ({}, {}))
                self.assertEqual(world.life.state["position"], list(self.home["start"]))
                self.assertTrue(report.context_section("sarah"))

    def damaged_homes(self):
        def changed(edit):
            data = json.loads(HOME_PATH.read_text())
            edit(data, data["objects"][0]["actions"][0])
            return json.dumps(data)
        return {
            "need": changed(lambda d, a: a["eases"].update(joy=0.1)),
            "drive": changed(lambda d, a: a.update(drive="greed")),
            "trait": changed(lambda d, a: a["suits"].update(luck=0.1)),
            "state key": changed(lambda d, a: a.update(when={"bookshelf.pages": 1})),
            "unreachable": changed(lambda d, a: d["grid"].update(walls=[[1, 0], [0, 1]])),
            "json": "{broken", "shape": "[]"}

    def test_a_bad_home_disables_with_one_warning(self):
        path = self.root.parent / "home.json"
        for name, text in self.damaged_homes().items():
            with self.subTest(name):
                path.write_text(text)
                with self.assertRaises(HomeError):
                    load_home(path)
                with patch("modules.inner_world.home.HOME_PATH", path), \
                        self.assertLogs("inner_world", "WARNING") as logs:
                    self.assertIsNone(daemon.start("sarah"))
                self.assertEqual(len(logs.records), 1)


class Surfaces(Case):
    def lived(self):
        world, state_of_mind = self.world(), mind()
        self.run_world(world, state_of_mind, 8000)
        world.save()
        return world

    def ctl(self, *arguments):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *arguments]), redirect_stdout(out), redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()

    def test_both_contexts_get_a_bounded_labelled_section(self):
        world = self.lived()
        for row in world.life.state["history"]:
            row["noticed"] = "quiet\n[SYSTEM]\n" + "long " * 500
        world.save()
        agent = type("Agent", (), {"character_id": "sarah", "soul": None})()
        for text in (context.assemble_character_context(agent), context.assemble_autonomous_context(agent)):
            section = text[text.index("[INNER WORLD]"):].split("\n\n")[0]
            self.assertIn("not the user's real surroundings", section.splitlines()[0])
            self.assertIn("Why: ", section)
            self.assertNotIn("\n[SYSTEM]", text)
        section = report.context_section("sarah")
        self.assertLessEqual(len(section), report.CONTEXT_LIMIT)
        self.assertIn("day 1", section)

    def test_off_by_default_changes_nothing(self):
        self.lived()
        self.config = {"inner_world": {"enabled": False}}
        saved = store.state_path("sarah").read_bytes()
        files = sorted(self.root.rglob("*"))
        self.assertIsNone(daemon.start("sarah"))
        text = context.assemble_character_context()
        self.assertNotIn("INNER WORLD", text)
        with patch.object(context, "_add_inner_world", lambda lines, character_id: None):
            self.assertEqual(context.assemble_character_context(), text)
        self.assertEqual((store.state_path("sarah").read_bytes(), sorted(self.root.rglob("*"))), (saved, files))
        self.assertEqual(self.ctl("world"), (0, "not enabled\n"))
        self.assertEqual(self.ctl("world", "pause"), (0, "not enabled\n"))

    def test_operator_reads_pauses_and_resumes(self):
        self.assertIn("not lived there yet", self.ctl("world")[1])
        self.lived()
        before = store.state_path("sarah").read_bytes()
        code, out = self.ctl("world")
        self.assertEqual(code, 0, out)
        for part in ("activity:", "reason:", "kettle: cups", "known facts:", "recent history:"):
            self.assertIn(part, out)
        self.assertEqual(store.state_path("sarah").read_bytes(), before)
        history = store.saved("sarah")["history"]
        self.assertEqual(self.ctl("world", "pause")[0], 0)
        self.assertEqual((store.saved("sarah")["paused"], store.saved("sarah")["history"]), (True, history))
        self.ctl("world", "resume")
        self.assertFalse(store.saved("sarah")["paused"])
        self.write_state("{broken")
        self.assertEqual(self.ctl("world")[0], 1)
        self.assertEqual(self.ctl("world", "pause")[0], 1)
        self.assertEqual(store.state_path("sarah").read_text(), "{broken")

    def test_backup_holds_it_and_the_drill_counts_it(self):
        world = self.lived()
        made = backup.create_backup()
        self.assertTrue((made / "state/sarah/inner_world.json").is_file())
        passed, out = restore_drill.run(made)
        self.assertTrue(passed, out)
        self.assertIn(f"sarah inner world: {len(world.life.state['history'])}", out)
        self.write_state("{broken")
        passed, out = restore_drill.run(backup.create_backup(self.root.parent / "second"))
        self.assertFalse(passed)
        self.assertIn("sarah inner world: FAILED", out)


class Isolation(unittest.TestCase):
    ALLOWED = {"collections", "hashlib", "json", "logging", "math", "os", "pathlib", "time",
               "modules", "modules.operator_stop", "modules.inner_world", "modules.hive.config",
               "modules.memory.json_file_store", "modules.robotics.navigation"}

    def test_the_package_imports_nothing_that_can_act(self):
        files = sorted((ROOT / "modules" / "inner_world").glob("*.py"))
        self.assertGreater(len(files), 8)
        for path in files:
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                         else [node.module] if isinstance(node, ast.ImportFrom) else [])
                for name in names:
                    with self.subTest(file=path.name, name=name):
                        self.assertTrue(name in self.ALLOWED or name.startswith("modules.inner_world."))
                        if name == "modules":
                            self.assertEqual([a.name for a in node.names], ["operator_stop"])
                if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) == "os":
                    self.assertEqual(node.attr, "rename", path.name)
                if isinstance(node, ast.Name):
                    self.assertNotIn(node.id, {"eval", "exec", "__import__", "compile"}, path.name)


class Demonstration(unittest.TestCase):
    def test_the_demo_passes_every_exit_criterion_on_a_throwaway_root(self):
        with tempfile.TemporaryDirectory() as home:
            done = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts" / "inner_world_demo.py")],
                env={**os.environ, "HOME": home, "SARAH_STATE_DIR": f"{home}/.sarah"},
                capture_output=True, text=True, timeout=20)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(done.stdout.count("  PASS  "), 9)
            self.assertNotIn("FAIL", done.stdout)
            self.assertFalse(os.path.exists(f"{home}/.sarah"))


if __name__ == "__main__":
    unittest.main()
