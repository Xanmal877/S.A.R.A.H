"""#164: her history lines stop repeating; the words are made from stored facts and change no choice."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from modules.inner_world import store
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from test_inner_world_half_year import SEEDS, her_mind, run


def lived(days=7, seed=7, words=None):
    """The history rows of one short life."""
    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, SARAH_STATE_DIR=root):
        home, mind, rows = load_home(), her_mind(), []
        if words is not None:
            home["diary"] = words
        state = store.initial_state(home)
        state["seed"] = seed
        life = InnerLife(home, state, on_outcome=lambda *_: rows.append(state["history"][-1]))
        for _ in range(days * 1440):
            mind.tick(6.0)
            life.tick(60, mind)
        return rows


class HalfAYearOfLines(unittest.TestCase):
    def test_under_three_quarters_repeat_with_digits_ignored(self):
        with ProcessPoolExecutor(mp_context=multiprocessing.get_context("fork")) as pool:
            for seed, result in zip(SEEDS, pool.map(run, SEEDS)):
                rows = result["rows"]
                lines = {(action, re.sub(r"\d+", "#", noticed)) for _, action, noticed in rows}
                self.assertLess(1 - len(lines) / len(rows), 0.75, seed)


class Wording(unittest.TestCase):
    def test_the_words_change_no_choice(self):
        plain = {**load_home()["diary"], "say": {}, "tails": {}}
        worded, bare = lived(), lived(words=plain)
        self.assertEqual([(r["at"], r["action"], r["succeeded"]) for r in worded],
                         [(r["at"], r["action"], r["succeeded"]) for r in bare])
        self.assertNotEqual([r["noticed"] for r in worded], [r["noticed"] for r in bare])

    def test_the_same_seed_writes_the_same_lines(self):
        self.assertEqual(lived(), lived())

    def test_she_says_one_thing_in_many_ways_without_counting(self):
        rows = lived()
        for action, least in (("nap", 10), ("make_tea", 10), ("play_music", 5)):
            lines = {row["noticed"] for row in rows if row["action"] == action and not row["story"]}
            self.assertGreater(len(lines), least, action)
            self.assertFalse([line for line in lines if "cup number" in line])

    def test_a_worded_line_stays_under_110_characters(self):
        from modules.inner_world import diary
        home = load_home()
        state = store.initial_state(home)
        known = {name: next(iter(values)) for name, values in home["diary"]["tails"].items()}
        for second in range(300):
            state["world_seconds"] = second
            line = diary.line(home, state, "nap", "She rested and woke lighter.", known, str, 109)
            self.assertLess(len(line), 110)

    def test_a_tail_says_only_what_the_state_holds(self):
        from modules.inner_world import diary
        home = load_home()
        state = store.initial_state(home)
        state.update(world_seconds=100_000.0, tries={"nap": [False, True]}, last_done={"nap": 99_000.0},
                     history=[{"action": "make_tea", "at": 99_000.0}])
        around = {"day": int((home["clock_start"] + 100_000) // 86400), "weather": "raining", "season": "spring"}
        known = diary.facts(home, state, "nap", True, 0.45, around)
        self.assertEqual({key: known[key] for key in ("after", "weather", "gap", "last", "hope", "today")},
                         {"after": "make_tea", "weather": "raining", "gap": "soon", "last": "better",
                          "hope": "lucky", "today": None})

    def test_damaged_wording_is_refused(self):
        from modules.inner_world import diary
        with self.assertRaises(ValueError):
            diary.check({"say": {"x": []}, "tails": {}})


if __name__ == "__main__":
    unittest.main()
