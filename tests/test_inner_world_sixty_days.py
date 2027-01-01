"""#95: sixty days at home stay varied. Uses only what the first version of the home had too,
so the same file shows the old behaviour failing there."""
from collections import Counter
from datetime import datetime, timedelta
import functools
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from modules.inner_world import store
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.soul import personality_growth as growth
from modules.soul.mental_state.mental_state import MentalState

DAYS, STEP_S = 60, 60
SARAH = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}


def what_is_there(row, objects, authored):
    """A sight or result without its counting, plus which box of books and which project it is."""
    text = re.sub(r"\d+", "#", f"{authored} {row['story']}")
    box, made = objects.get("bookshelf", {}).get("box"), objects.get("workbench", {}).get("made")
    return {(row["action"], text), ("box", box), ("project", made)}


def sixty_days(seed=7):
    home, mind = load_home(), MentalState()
    for name, value in SARAH.items():
        setattr(mind.mbti, name, value)
    mind.startup(False, {})
    home["world"].path_to = functools.cache(home["world"].path_to)  # the walls never move
    result = {"home": home, "done": Counter(), "idle": 0, "low": 1.0, "high": 0.0,
              "weeks": [set() for _ in range(0, DAYS, 7)]}
    midnight = datetime(2027, 1, 1).astimezone()

    def finished(action, outcome):
        now = life.state["world_seconds"]
        result["done"][action["id"]] += 1
        week = int(now // (7 * 86400))
        if week < len(result["weeks"]):
            result["weeks"][week] |= what_is_there(life.state["history"][-1], life.state["objects"],
                                                    life.authored(outcome))
        if outcome["succeeded"] and action.get("shapes"):
            growth.experience("sarah", action["shapes"], "test", f"home:{action['id']}",
                              now=midnight + timedelta(seconds=now))

    state = store.initial_state(home)
    state["seed"] = seed
    life = InnerLife(home, state, on_outcome=finished)
    for _ in range(DAYS * 86400 // STEP_S):
        mind.tick(STEP_S * 0.1)
        life.tick(STEP_S, mind)
        result["idle"] += life.state["activity"] is None
        values = mind.needs.to_dict().values()
        result["low"], result["high"] = min(result["low"], *values), max(result["high"], *values)
    result["idle"] /= DAYS * 86400 / STEP_S
    result["shifts"] = growth.read("sarah")["shifts"]
    return result


class SixtyDaysAtHome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, SARAH_STATE_DIR=root):
            cls.lived = sixty_days()

    def test_no_action_fills_more_than_three_tenths_of_her_doings(self):
        done = self.lived["done"]
        action, count = done.most_common(1)[0]
        self.assertLessEqual(count / sum(done.values()), 0.3, action)

    def test_there_is_something_new_in_every_week(self):
        seen = set()
        for week, there in enumerate(self.lived["weeks"], 1):
            self.assertTrue(there - seen, f"nothing new in week {week}")
            seen |= there

    def test_she_has_quiet_time_and_her_needs_stay_in_range(self):
        self.assertTrue(0.3 <= self.lived["idle"] <= 0.75, self.lived["idle"])
        self.assertGreaterEqual(self.lived["low"], 0.0)
        self.assertLessEqual(self.lived["high"], 1.0)

    def test_every_object_is_used(self):
        actions = self.lived["home"]["actions"]
        used = {actions[name]["object"] for name in self.lived["done"]}
        self.assertEqual(used, {action["object"] for action in actions.values()})

    def test_no_trait_moves_by_more_than_about_three_points(self):
        self.assertTrue(all(abs(shift) <= 3 for shift in self.lived["shifts"].values()),
                        self.lived["shifts"])


if __name__ == "__main__":
    unittest.main()
