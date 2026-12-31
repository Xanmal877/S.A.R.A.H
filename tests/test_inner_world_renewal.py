"""#95: things to do that come back, getting used to them, curiosity and expectation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from modules.inner_world import experience, report, store
from modules.inner_world.choice import chosen, rank_actions
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.world import holds, renew, surroundings
from modules.soul.mental_state.mental_state import MentalState

SAVED_V1 = Path(__file__).with_name("inner_world_saved_v1.json")
DAY = 86400
OUTDOOR = ("walk_path", "search_pond", "climb_hill", "feed_birds", "pick_apple", "lantern_watch")


def pass_time(home, state, seconds):
    state["world_seconds"] += seconds
    now = state["world_seconds"]
    renew(home, state["objects"], state["facts"],
          surroundings(home, state["seed"], state["objects"], now), now)
CALM = {"hunger": 0.05, "thirst": 0.05, "fatigue": 0.2, "boredom": 0.0, "loneliness": 0.0}
SARAH = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}


def mind(**needs):
    result = MentalState()
    for name, value in SARAH.items():
        setattr(result.mbti, name, value)
    result.startup(False, {"needs": {**CALM, **needs}})
    return result


def rows(home, state_of_mind, **changes):
    state = store.initial_state(home)
    arguments = {"position": home["start"], "objects": state["objects"], "facts": {},
                 "last_done": {}, "now": 0.0, **changes}
    ranked = rank_actions(home, needs=state_of_mind.needs.to_dict(), drives=state_of_mind.drives.to_dict(),
                          traits=state_of_mind.mbti.to_dict(), **arguments)
    return ranked, {row["id"]: row for row in ranked}


class Renewing(unittest.TestCase):
    def setUp(self):
        self.home = load_home()

    def saved(self):
        return store.clean(json.loads(SAVED_V1.read_text()), self.home)

    def test_a_home_saved_by_the_first_version_keeps_its_progress(self):
        raw, state = json.loads(SAVED_V1.read_text()), self.saved()
        for name, fields in raw["objects"].items():
            for key, value in fields.items():
                self.assertEqual(state["objects"][name][key], value, f"{name}.{key}")
        self.assertEqual((state["objects"]["bookshelf"]["read"], state["objects"]["workbench"]["steps"]),
                         (12, 5))
        self.assertEqual(state["objects"]["bookshelf"]["box"], 1)
        for key in ("position", "facts", "history", "world_seconds", "seed", "last_done"):
            self.assertEqual(state[key], raw[key], key)

    def test_the_shelf_refills_and_the_workbench_moves_on(self):
        state = self.saved()
        objects = state["objects"]
        pass_time(self.home, state, 0)
        self.assertEqual((objects["bookshelf"]["read"], objects["workbench"]["steps"]), (12, 5))
        pass_time(self.home, state, 2 * DAY)
        self.assertEqual((objects["workbench"]["steps"], objects["workbench"]["made"]), (0, 1))
        self.assertEqual(objects["bookshelf"]["read"], 12)
        pass_time(self.home, state, DAY)
        self.assertEqual((objects["bookshelf"]["read"], objects["bookshelf"]["box"]), (0, 2))
        self.assertNotEqual(state["facts"]["shelf"]["value"], "finished")
        self.assertNotEqual(state["facts"]["clock"]["value"], "finished")

    def test_projects_and_flowers_follow_their_lists(self):
        state = self.saved()
        names = []
        for made in range(5):
            state["objects"]["workbench"]["made"] = made
            names.append(surroundings(self.home, 1, state["objects"], 0)["project"])
        self.assertEqual(names, ["clock", "birdhouse", "kite", "small boat", "clock"])
        flowers = []
        for sowings in range(1, 4):
            state["objects"]["garden"]["sowings"] = sowings
            flowers.append(surroundings(self.home, 1, state["objects"], 0)["flower"])
        self.assertEqual(len(set(flowers)), 3)

    def test_the_garden_wilts_and_can_be_replanted(self):
        state = self.saved()
        pass_time(self.home, state, 0)
        self.assertIsNone(state["objects"]["garden"]["planted_at"])
        self.assertEqual(state["facts"]["flowers"]["value"], "wilted")

    def test_finds_come_from_the_seed_and_the_day(self):
        objects = store.initial_state(self.home)["objects"]
        keys = ("pond_find", "hill_find", "bird", "night_visitor", "path_sight")
        def finds(seed, day):
            around = surroundings(self.home, seed, objects, day * DAY)
            return tuple(around[key] for key in keys)
        self.assertEqual(finds(7, 3), tuple(
            surroundings(load_home(), 7, objects, 3 * DAY + 60)[key] for key in keys))
        self.assertGreater(len({finds(7, day) for day in range(20)}), 10)
        self.assertNotEqual([finds(7, day) for day in range(5)], [finds(8, day) for day in range(5)])

    def test_weather_and_night_decide_what_is_possible_outside(self):
        objects = store.initial_state(self.home)["objects"]
        for night, wet in ((False, False), (False, True), (True, False), (True, True)):
            around = {"night": night, "wet": wet}
            opened = [a for a in OUTDOOR
                      if holds(self.home["actions"][a]["when"], objects, around)]
            expected = [] if wet else ["lantern_watch"] if night else list(OUTDOOR[:-1])
            self.assertEqual(opened, expected, around)

    def test_the_second_area_is_walked_to_from_the_house(self):
        path = self.home["world"].path_to
        for action in OUTDOOR:
            self.assertIn((9, 4), path(self.home["start"], self.home["actions"][action]["cell"]))


class Habit(unittest.TestCase):
    def setUp(self):
        self.home = load_home()

    def test_familiarity_rises_and_fades_over_two_days(self):
        state = store.initial_state(self.home)
        experience.record(state, "make_tea", True, 0.0)
        one = experience.familiarity(state["familiar"]["make_tea"], 0.0)
        experience.record(state, "make_tea", True, 0.0)
        entry = state["familiar"]["make_tea"]
        self.assertGreater(experience.familiarity(entry, 0.0), one)
        self.assertLess(experience.familiarity(entry, 2 * DAY), 0.05)
        for _ in range(10):
            experience.record(state, "make_tea", True, 0.0)
        worn = {"make_tea": state["familiar"]["make_tea"]}
        _, by_id = rows(self.home, mind(thirst=0.4), familiar=worn)
        self.assertEqual(by_id["make_tea"]["familiarity"], experience.FAMILIAR_FLOOR)

    def test_habit_never_keeps_her_from_a_pressing_need(self):
        worn = {name: {"level": 1.0, "at": 0.0} for name in self.home["actions"]}
        ranked, by_id = rows(self.home, mind(thirst=0.8), familiar=worn, tries={
            name: [True] for name in self.home["actions"]})
        self.assertEqual(by_id["make_tea"]["familiarity"], 1.0)
        self.assertEqual(chosen(ranked)["id"], "make_tea")

    def test_the_reason_says_when_habit_changed_the_choice(self):
        state = store.initial_state(self.home)
        state.update(position=[0, 3], familiar={"write_letter": {"level": 1.0, "at": 0.0}},
                     tries={name: [True] for name in self.home["actions"]})
        InnerLife(self.home, state).tick(0.5, mind(loneliness=0.55))
        self.assertEqual(state["activity"]["action"], "play_music")
        self.assertIn("a change from letters", state["decision"]["reason"])


class Curiosity(unittest.TestCase):
    def setUp(self):
        self.home = load_home()

    def test_the_new_and_the_out_of_date_get_a_bonus_that_ends(self):
        bored = mind(boredom=0.6)
        explore = bored.drives.explore
        _, fresh = rows(self.home, bored)
        self.assertEqual(fresh["read_book"]["curiosity"], experience.CURIOSITY * explore)
        _, tried = rows(self.home, bored, tries={"read_book": [True]})
        self.assertEqual((tried["read_book"]["curiosity"], tried["read_book"]["curious"]), (0.0, None))
        facts = {"sky": {"value": "covered", "at": 0.0}}
        _, stale = rows(self.home, bored, facts=facts, now=4000.0, tries={"watch_weather": [True]})
        self.assertEqual(stale["watch_weather"]["curious"], "she no longer knows how it stands")
        _, knows = rows(self.home, bored, facts=facts, now=10.0, tries={"watch_weather": [True]})
        self.assertIsNone(knows["watch_weather"]["curious"])

    def test_the_reason_names_it(self):
        state = store.initial_state(self.home)
        InnerLife(self.home, state).tick(0.5, mind(boredom=0.9))
        self.assertIn("it is new to her", state["decision"]["reason"])


class Expectation(unittest.TestCase):
    def setUp(self):
        self.home = load_home()

    def test_chance_is_an_average_of_the_last_twenty_tries(self):
        self.assertEqual(experience.chance([]), 0.5)
        self.assertAlmostEqual(experience.chance([True, True]), 0.75)
        self.assertAlmostEqual(experience.chance([False] * 30 + [True] * 20), 21 / 22)
        self.assertAlmostEqual(experience.expectation_scale(0.0), 0.7)
        self.assertEqual(experience.expectation_scale(0.5), 1.0)
        self.assertAlmostEqual(experience.expectation_scale(1.0), 1.1)

    def finish_stargazing(self, tries):
        seed = next(s for s in range(100)
                    if surroundings(self.home, s, self.home["state"], 900)["weather"] != "clear")
        state = store.initial_state(self.home)
        state.update(seed=seed, position=[8, 0], tries={"stargaze": tries}, activity={
            "action": "stargaze", "phase": "doing", "walked": 0.0, "progress": 0.0, "started": 0.0,
            "reason": "test", "numbers": {}})
        InnerLife(self.home, state).tick(900, mind(boredom=0.8))
        return state

    def test_the_outcome_keeps_expected_against_actual_and_says_a_surprise(self):
        state = self.finish_stargazing([True] * 6)
        row = state["history"][-1]
        self.assertEqual((row["expected"], row["succeeded"]), (0.875, False))
        self.assertEqual(row["surprise"], 0.875)
        self.assertIn("That surprised her: she had given it 88%.", row["noticed"])
        self.assertEqual(state["tries"]["stargaze"], [True] * 6 + [False])
        self.assertNotIn("surprised", self.finish_stargazing([])["history"][-1]["noticed"])

    def test_an_older_save_remembers_its_tries(self):
        state = store.clean(json.loads(SAVED_V1.read_text()), self.home)
        history = json.loads(SAVED_V1.read_text())["history"]
        self.assertEqual(sum(map(len, state["tries"].values())), len(history))
        self.assertEqual(state["familiar"], {})

    def test_damaged_memories_are_dropped(self):
        state = store.clean({"tries": {"nap": [True, 1, "x"], "gone": [True], "make_tea": 3},
                             "familiar": {"nap": {"level": 9, "at": 0}, "make_tea": 2}}, self.home)
        self.assertEqual((state["tries"], state["familiar"]), ({"nap": [True]}, {}))


class Reports(unittest.TestCase):
    def test_the_section_and_the_operator_see_the_expectation(self):
        home = load_home()
        state = store.initial_state(home)
        InnerLife(home, state).tick(0.5, mind(boredom=0.9))
        section = report.render_section(home, state)
        self.assertIn("she gives it 50% to work", section)
        self.assertIn("simulated", section.splitlines()[0])
        self.assertLessEqual(len(section), report.CONTEXT_LIMIT)
        view = "\n".join(report.operator_view(home, state))
        self.assertIn("expectation: 50% that it works", view)
        self.assertNotIn("familiarity", view)

    def test_the_demo_meets_the_renewal_criteria(self):
        demo = Path(__file__).resolve().parents[1] / "scripts" / "inner_world_demo.py"
        with tempfile.TemporaryDirectory() as home:
            done = subprocess.run([sys.executable, "-B", str(demo)], capture_output=True, text=True,
                                  env={**os.environ, "HOME": home, "SARAH_STATE_DIR": f"{home}/.sarah"},
                                  timeout=20)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.count("  MET  "), 2)


if __name__ == "__main__":
    unittest.main()
