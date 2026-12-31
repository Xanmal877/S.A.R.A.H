"""#95: things to do that come back, getting used to them, curiosity and expectation."""
import json
from pathlib import Path
import unittest

from modules.inner_world import store
from modules.inner_world.home import load_home
from modules.inner_world.world import holds, renew, surroundings

SAVED_V1 = Path(__file__).with_name("inner_world_saved_v1.json")
DAY = 86400
OUTDOOR = ("walk_path", "search_pond", "climb_hill", "feed_birds", "pick_apple", "lantern_watch")


def pass_time(home, state, seconds):
    state["world_seconds"] += seconds
    now = state["world_seconds"]
    renew(home, state["objects"], state["facts"],
          surroundings(home, state["seed"], state["objects"], now), now)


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


if __name__ == "__main__":
    unittest.main()
