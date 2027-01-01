"""A talk with him happens to her (#182)."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules import operator_stop
from modules.hive import config as hive_config
from modules.inner_world import daemon, report, store
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.soul import attended
from modules.soul.mental_state.mental_state import MentalState

ON = {"inner_world": {"enabled": True}}
SARAH = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}
TIRED = {"fatigue": 0.9, "exhaustion": 0.8, "hunger": 0.0, "thirst": 0.0, "boredom": 0.0, "loneliness": 0.0}
NOW = 1_800_000_000.0


def mind(**needs):
    result = MentalState()
    for name, value in SARAH.items():
        setattr(result.mbti, name, value)
    result.startup(False, {"needs": {**TIRED, **needs}})
    return result


class Case(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(folder), "SARAH_STATE_DIR": str(folder / ".sarah")}))
        self.enterContext(patch.object(hive_config, "load_config", lambda: dict(ON)))
        self.enterContext(patch.object(operator_stop, "is_stopped", lambda: False))
        self.enterContext(patch("time.time", lambda: self.wall))
        self.wall, self.clock = NOW, 0.0
        self.mind = mind()
        self.world = self.start()

    def start(self):
        return daemon.LiveWorld("sarah", load_home(), clock=lambda: self.clock, wall=lambda: self.wall)

    @property
    def state(self):
        return self.world.life.state

    def run_for(self, seconds):
        for _ in range(seconds):
            self.clock += 1
            self.wall += 1
            self.world.tick(self.mind)

    def until_doing(self, action):
        self.run_for(1)
        for _ in range(100):
            if (self.state["activity"] or {}).get("phase") == "doing":
                break
            self.run_for(1)
        self.assertEqual(self.state["activity"]["action"], action)
        self.run_for(20)

    def he_speaks(self):
        store.visit("sarah", self.wall)
        self.run_for(1)

    def talks(self):
        return [row for row in self.state["history"] if row["action"] == "talk"]


class HeWalksIn(Case):
    def test_her_nap_stops_where_it_is_and_she_goes_back_to_it(self):
        self.until_doing("nap")
        left = dict(self.state["activity"])
        self.he_speaks()
        self.assertIsNone(self.state["activity"])
        self.assertEqual(self.state["talk"]["left"], left)
        self.assertIn("he walked in on a nap", report.context_section("sarah"))
        seconds = self.state["world_seconds"]
        self.run_for(290)
        self.assertIsNone(self.state["activity"])
        self.assertEqual(self.state["world_seconds"], seconds + 290)
        self.run_for(20)
        self.assertEqual(len(self.talks()), 1)
        self.assertEqual(self.state["activity"]["action"], "nap")
        self.assertGreaterEqual(self.state["activity"]["progress"], left["progress"])
        self.assertNotIn("talk", self.state)

    def test_a_whole_talk_is_one_row_of_what_he_interrupted_and_how_long(self):
        self.until_doing("nap")
        for _ in range(5):
            self.he_speaks()
            self.run_for(200)
        self.assertEqual(self.talks(), [])
        self.run_for(200)
        rows = self.talks()
        self.assertEqual(len(rows), 1)
        self.assertIn(rows[0]["noticed"], load_home()["diary"]["talk"]["say"]["nap"]["long"])

    def test_the_note_holds_a_number_and_a_time_and_nothing_else(self):
        self.until_doing("nap")
        store.visit("sarah", self.wall)
        self.assertEqual(store.saved("sarah")["visit"], {"seq": 1, "at": self.wall})

    def test_what_no_longer_pulls_is_dropped_and_she_decides_afresh(self):
        self.until_doing("nap")
        self.he_speaks()
        self.mind.needs.fatigue = self.mind.needs.exhaustion = 0.0
        self.mind.needs.boredom = 0.9
        self.run_for(320)
        self.assertEqual(len(self.talks()), 1)
        self.assertNotEqual((self.state["activity"] or {}).get("action"), "nap")

    def test_when_idle_it_says_so(self):
        self.mind = mind(fatigue=0.0, exhaustion=0.0)
        self.run_for(5)
        self.he_speaks()
        self.assertIn("she was not in the middle of anything", report.context_section("sarah"))
        self.run_for(320)
        self.assertIn(self.talks()[0]["noticed"], load_home()["diary"]["talk"]["say"]["idle"]["brief"])

    def test_the_context_knows_before_the_life_has_looked_up(self):
        self.until_doing("nap")
        self.world.save()
        store.visit("sarah", self.wall)
        self.assertIn("with him; he walked in on a nap", report.context_section("sarah"))

    def test_a_save_between_the_note_and_the_tick_keeps_the_note(self):
        self.until_doing("nap")
        store.visit("sarah", self.wall)
        self.world.save()
        self.run_for(1)
        self.assertIn("talk", self.state)

    def test_a_request_during_a_talk_still_wins(self):
        self.until_doing("nap")
        self.he_speaks()
        store.ask("sarah", "make_tea")
        self.run_for(30)
        self.assertEqual(self.state["activity"]["action"], "make_tea")
        self.assertIsNone(self.state["talk"]["left"])
        self.run_for(600)
        self.assertCountEqual([row["action"] for row in self.state["history"]][-2:], ["make_tea", "talk"])

    def test_an_old_note_is_ignored(self):
        self.until_doing("nap")
        store.visit("sarah", self.wall - 300)
        self.run_for(2)
        self.assertNotIn("talk", self.state)
        self.assertEqual(self.state["activity"]["action"], "nap")

    def test_a_talk_open_across_a_restart_ends_once(self):
        self.until_doing("nap")
        self.he_speaks()
        self.world.save()
        self.wall += 3600
        self.world = self.start()
        self.run_for(3)
        self.assertEqual(len(self.talks()), 1)
        self.assertEqual(self.state["activity"]["action"], "nap")

    def test_a_paused_home_takes_no_note(self):
        self.until_doing("nap")
        store.set_paused("sarah", True)
        store.visit("sarah", self.wall)
        self.assertNotIn("visit", store.saved("sarah"))

    def test_a_stopped_world_takes_no_note(self):
        self.until_doing("nap")
        with patch.object(operator_stop, "is_stopped", lambda: True):
            attended.message(type("A", (), {"character_id": "sarah"})())
        self.assertNotIn("visit", store.saved("sarah"))

    def test_only_her_and_only_a_home_she_has_lived_in(self):
        attended.message(type("A", (), {"character_id": "other"})())
        self.assertNotIn("visit", store.saved("sarah"))
        os.remove(store.state_path("sarah"))
        attended.message(type("A", (), {"character_id": "sarah"})())
        self.assertFalse(store.state_path("sarah").exists())

    def test_an_unattended_round_leaves_none(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("mainAgent.py", "modules/tools/tool_orchestrator.py"):
            self.assertNotIn("attended.message", (root / name).read_text(encoding="utf-8"))


class TheWords(unittest.TestCase):
    def test_at_least_twelve_short_wordings_without_similes(self):
        say = load_home()["diary"]["talk"]["say"]
        lines = [line for sizes in say.values() for texts in sizes.values() for line in texts]
        self.assertGreaterEqual(len(set(lines)), 12)
        for line in lines:
            self.assertLessEqual(len(line), 70)
            self.assertNotRegex(line, r"\blike\b|\bas \w+ as\b")


class NoVisit(unittest.TestCase):
    # sha256 of every history row of 30 simulated days, taken on c2cffd6, before visits existed
    BASE = {7: (1350, "daeb8a37692e59df6044a2288b44947e294be262d65c9f56f52f36a5fb86502d"),
            23: (1354, "71502c9749dbf13907e8d0d81c83a7a587de511f9ecb02ba9d5f9541ac9ef446")}

    def month(self, seed):
        home, her, rows = load_home(), MentalState(), []
        for name, value in SARAH.items():
            setattr(her.mbti, name, value)
        her.startup(False, {})
        state = dict(store.initial_state(home), seed=seed)
        life = InnerLife(home, state, on_outcome=lambda *_: rows.append(
            json.dumps(state["history"][-1], sort_keys=True)))
        for _ in range(30 * 1440):
            her.tick(6.0)
            life.tick(60, her)
        self.assertEqual({"visit", "visited", "talk"} & set(state), set())
        return len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest()

    def test_thirty_days_without_a_visit_are_the_same_rows_byte_for_byte(self):
        for seed, expected in self.BASE.items():
            with self.subTest(seed=seed):
                self.assertEqual(self.month(seed), expected)


if __name__ == "__main__":
    unittest.main()
