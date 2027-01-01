"""#116: half a year at home with seasons and stories that continue."""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
import functools
import json
import multiprocessing
import os
from pathlib import Path
import re
import tempfile
import unittest

from modules.inner_world import report, store
from modules.inner_world.home import HOME_PATH, HomeError, load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.world import surroundings
from modules.soul import personality_growth as growth
from modules.soul.mental_state.mental_state import MentalState

HERE = Path(__file__).parent
BASE_HOME = HERE / "inner_world_home_base.json"
BASE_SAVE = HERE / "inner_world_saved_base.json"
SARAH = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}
DAYS, SEEDS = 182, (7, 23)


def her_mind():
    mind = MentalState()
    for name, value in SARAH.items():
        setattr(mind.mbti, name, value)
    mind.startup(False, {})
    return mind


def things(row, authored):
    """What is new in a history row: the authored outcome, before her diary words it, and any story."""
    plain = re.sub(r"\d+", "#", authored)
    return [(row["action"], text) for text in (plain, row.get("story", "")) if text]


class Diary:
    """Collects what one run did, and shapes her as the daemon would."""

    def __init__(self, home):
        self.home, self.seen, self.weeks = home, set(), [0] * (DAYS // 7)
        self.done, self.drives, self.used, self.rows = Counter(), Counter(), set(), []
        self.midnight = datetime(2027, 1, 1).astimezone()
        self.life = None

    def finished(self, action, outcome):
        row = self.life.state["history"][-1]
        week = int(row["at"] // (7 * 86400))
        fresh = [thing for thing in things(row, self.life.authored(outcome)) if thing not in self.seen]
        self.seen.update(fresh)
        if week < len(self.weeks):
            self.weeks[week] += len(fresh)
        self.done[action["id"]] += 1
        self.drives[action["drive"]] += 1
        seasons = self.home.get("seasons")
        if seasons:
            day = int((self.home["clock_start"] + row["at"]) // 86400)
            season = seasons["names"][day // seasons["days"] % len(seasons["names"])]
            self.used.add((season, action["object"]))
        self.rows.append([row["at"], action["id"], row["noticed"]])
        if outcome["succeeded"] and action.get("shapes"):
            growth.experience("sarah", action["shapes"], "test", f"home:{action['id']}",
                              now=self.midnight + timedelta(seconds=row["at"]))


def run(seed, days=DAYS, step=60, path=None):
    """One life from the start, on a state root of its own."""
    with tempfile.TemporaryDirectory() as root:
        os.environ["SARAH_STATE_DIR"] = root
        home, mind = load_home(path), her_mind()
        home["world"].path_to = functools.cache(home["world"].path_to)  # the walls never move
        diary = Diary(home)
        state = store.initial_state(home)
        state["seed"] = seed
        diary.life = InnerLife(home, state, on_outcome=diary.finished)
        idle, low, high = 0, 1.0, 0.0
        for _ in range(days * 86400 // step):
            mind.tick(step * 0.1)
            diary.life.tick(step, mind)
            idle += state["activity"] is None
            values = mind.needs.to_dict().values()
            low, high = min(low, *values), max(high, *values)
        return {"weeks": diary.weeks[:days // 7], "done": diary.done, "drives": diary.drives,
                "used": diary.used, "rows": diary.rows, "idle": idle * step / (days * 86400),
                "low": low, "high": high, "shifts": growth.read("sarah")["shifts"],
                "stories": state.get("stories", {}), "kept": state.get("kept", [])}


class HalfAYear(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = load_home()
        jobs = {**{seed: (seed,) for seed in SEEDS}, "old": (7, 112, 60, BASE_HOME),
                "coarse": (7, 7), "again": (7, 7), "fine": (7, 7, 10)}
        with ProcessPoolExecutor(mp_context=multiprocessing.get_context("fork")) as pool:
            futures = {name: pool.submit(run, *job) for name, job in jobs.items()}
            cls.lived = {name: future.result() for name, future in futures.items()}

    def test_something_new_every_week_and_never_a_flood(self):
        for seed in SEEDS:
            weeks = self.lived[seed]["weeks"]
            self.assertEqual(len(weeks), 26)
            self.assertGreaterEqual(min(weeks), 5, weeks)
            self.assertLessEqual(max(weeks), 40, weeks)
            rows = self.lived[seed]["rows"]
            worded = {(action, re.sub(r"\d+", "#", noticed)) for _, action, noticed in rows}
            self.assertLess(1 - len(worded) / len(rows), 0.75, "the wording repeats")

    def test_the_old_home_runs_out(self):
        later = self.lived["old"]["weeks"][8:]
        self.assertGreater(sum(count < 5 for count in later), len(later) / 2, later)

    def test_balance(self):
        for seed in SEEDS:
            lived = self.lived[seed]
            action, count = lived["done"].most_common(1)[0]
            self.assertLessEqual(count / sum(lived["done"].values()), 0.25, action)
            self.assertTrue(0.3 <= lived["idle"] <= 0.75, lived["idle"])
            self.assertTrue(0.0 <= lived["low"] <= lived["high"] <= 1.0)
            self.assertEqual(set(lived["drives"]), {"explore", "rest", "social", "focus"})
            self.assertTrue(all(abs(shift) <= 3.5 for shift in lived["shifts"].values()), lived["shifts"])

    def test_every_object_is_used_in_every_season(self):
        objects = {action["object"] for action in self.home["actions"].values()}
        for seed in SEEDS:
            for season in self.home["seasons"]["names"]:
                used = {name for when, name in self.lived[seed]["used"] if when == season}
                self.assertEqual(used, objects, (seed, season))

    def test_every_story_reaches_its_end_and_leaves_one_line(self):
        self.assertGreaterEqual(len(self.home["stories"]), 6)
        for seed in SEEDS:
            for story in self.home["stories"]:
                reached = self.lived[seed]["stories"].get(story["id"], {}).get("stage", 0)
                self.assertEqual(reached, len(story["stages"]), (seed, story["id"]))
            self.assertCountEqual(self.lived[seed]["kept"], [s["keeps"] for s in self.home["stories"]])

    def test_the_same_seed_lives_the_same_week(self):
        self.assertEqual(self.lived["coarse"]["rows"], self.lived["again"]["rows"])

    def test_a_minute_a_tick_is_close_to_ten_seconds_a_tick(self):
        coarse, fine = self.lived["coarse"], self.lived["fine"]
        total = {name: sum(self.lived[name]["done"].values()) for name in ("coarse", "fine")}
        for action in set(coarse["done"]) | set(fine["done"]):
            self.assertAlmostEqual(coarse["done"][action] / total["coarse"],
                                   fine["done"][action] / total["fine"], delta=0.04, msg=action)
        self.assertAlmostEqual(coarse["idle"], fine["idle"], delta=0.05)
        self.assertAlmostEqual(coarse["weeks"][0], fine["weeks"][0], delta=6)


class Content(unittest.TestCase):
    def setUp(self):
        self.home = load_home()

    def test_the_amounts_the_brief_asks_for(self):
        lists = self.home["lists"]
        for name in ("pond_find", "hill_find", "path_sight"):
            for season, items in lists[name]["items"].items():
                self.assertGreaterEqual(len(set(items) - {"only ripples", "only wind and grass"}), 12,
                                        (name, season))
        self.assertGreaterEqual(len(set(lists["book"]["items"])), 60)
        self.assertGreaterEqual(len(set(lists["build"]["items"])), 10)
        self.assertGreaterEqual(len({f for items in lists["flower"]["items"].values() for f in items}), 12)

    def test_seasons_turn_every_twenty_eight_days(self):
        objects = self.home["state"]
        seen = [surroundings(self.home, 1, objects, day * 86400)["season"] for day in (0, 28, 56, 84, 112)]
        self.assertEqual(seen, ["spring", "summer", "autumn", "winter", "spring"])

    def test_built_things_change_what_is_possible(self):
        objects = json.loads(json.dumps(self.home["state"]))
        island = self.home["actions"]["raft_island"]["when"]
        self.assertEqual(island["workbench.built"], {"at_least": 4})
        self.assertEqual(objects["workbench"]["built"], 0)
        for built, name in enumerate(["clock", "bird house", "lens holder", "raft"]):
            objects["workbench"]["built"] = built
            self.assertEqual(surroundings(self.home, 1, objects, 0)["build"], name)

    def test_damaged_content_is_refused(self):
        def changed(edit):
            data = json.loads(HOME_PATH.read_text())
            edit(data)
            return json.dumps(data)
        bad = [changed(lambda d: d["lists"]["pond_find"]["items"].pop("winter")),
               changed(lambda d: d["stories"][0].update(on=["gone"])),
               changed(lambda d: d["stories"][0]["stages"][0].update(after=-1)),
               changed(lambda d: d["stories"].append(d["stories"][0])),
               changed(lambda d: d["seasons"].update(days=0))]
        with tempfile.TemporaryDirectory() as root:
            for number, text in enumerate(bad):
                path = Path(root, f"{number}.json")
                path.write_text(text)
                with self.subTest(number), self.assertRaises(HomeError):
                    load_home(path)


class Stories(unittest.TestCase):
    HOME = {"stories": [{"id": "s", "on": ["look"], "keeps": "kept line", "stages": [
        {"after": 2, "if": {"season": "summer"}, "says": "there", "waits": "not yet"},
        {"after": 1, "if": {"season": "winter"}, "says": "there too", "passes": "missed it", "late": 3}]}]}

    def test_a_stage_waits_passes_and_says_so(self):
        from modules.inner_world import stories
        state = {"stories": {}, "kept": [], "objects": {}}

        def on(day, season):
            return stories.advance(self.HOME, state, "look", {"day": day, "season": season}, 0.0)

        self.assertEqual([on(1, "summer"), on(2, "spring"), on(3, "spring")], ["", "not yet", ""])
        self.assertEqual([on(5, "summer"), on(6, "autumn"), on(9, "autumn")], ["there", "", "missed it"])
        self.assertEqual((state["kept"], on(30, "winter")), (["kept line"], ""))

    def test_only_thirty_lines_are_kept(self):
        from modules.inner_world import stories
        state = {"stories": {"s": {"stage": 1, "day": 0, "told": False}},
                 "kept": [str(n) for n in range(30)], "objects": {}}
        stories.advance(self.HOME, state, "look", {"day": 9, "season": "winter"}, 0.0)
        self.assertEqual((len(state["kept"]), state["kept"][-1]), (30, "kept line"))


class Memory(unittest.TestCase):
    def test_a_home_saved_before_this_keeps_its_progress_and_goes_on(self):
        home, raw = load_home(), json.loads(BASE_SAVE.read_text())
        state = store.clean(raw, home)
        for name, fields in raw["objects"].items():
            for key, value in fields.items():
                self.assertEqual(state["objects"][name][key], value, f"{name}.{key}")
        for key in ("position", "facts", "history", "world_seconds", "seed", "last_done"):
            self.assertEqual(state[key], raw[key], key)
        life, mind = InnerLife(home, state), her_mind()
        for _ in range(3 * 1440):
            mind.tick(6.0)
            life.tick(60, mind)
        self.assertGreater(state["history"][-1]["at"], raw["world_seconds"] + 2 * 86400)
        self.assertEqual(store.clean(json.loads(json.dumps(state)), home), state)

    def test_two_kept_lines_reach_context_and_all_reach_the_operator(self):
        home = load_home()
        state = store.initial_state(home)
        InnerLife(home, state).tick(0.5, her_mind())
        state["kept"] = ["first kept", "second kept", "third kept"]
        section = report.render_section(home, state)
        self.assertLessEqual(len(section), report.CONTEXT_LIMIT)
        self.assertIn("She keeps: second kept third kept", section)
        self.assertNotIn("first kept", section)
        view = "\n".join(report.operator_view(home, state))
        self.assertIn("what she keeps:\n  first kept\n  second kept\n  third kept", view)


if __name__ == "__main__":
    unittest.main()
