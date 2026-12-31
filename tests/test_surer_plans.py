"""#142: each plan says how sure she is of it, and between close ones the surer is taken."""
import json
from pathlib import Path
import tempfile
import unittest

from modules.inner_world import plan, store
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.soul.mental_state.mental_state import MentalState

CALM = {"hunger": 0.05, "thirst": 0.05, "fatigue": 0.2, "boredom": 0.05, "loneliness": 0.05}
NOW = 3000


def two_things(first, second):
    """Two things alike but for what they ease; each is futile when its own fact says so."""
    def thing(name, need, amount, cell):
        return {"id": name, "cell": [cell, 0], "state": {}, "name": name, "actions": [{
            "id": name, "label": name, "drive": "focus", "eases": {need: amount}, "seconds": 60,
            "futile_while": {name: "bad"}, "outcomes": [
                {"if": {}, "succeeded": True, "notices": name, "learns": {name: "good"}}]}]}
    fact = {"says": "it is good", "holds": None, "fades": 3600}
    raw = {"schema_version": 1, "clock_start": 0, "start": [2, 0], "renewals": [],
           "facts": {"old": fact, "fresh": fact},
           "weather": {"period_seconds": 3600, "kinds": ["clear"]},
           "grid": {"width": 5, "height": 1, "walls": []},
           "objects": [thing("old", "boredom", first, 1), thing("fresh", "thirst", second, 3)]}
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "home.json")
        path.write_text(json.dumps(raw))
        return load_home(path)


def decide(first, second):
    home = two_things(first, second)
    state = store.initial_state(home)
    state.update(world_seconds=NOW, next_decision=NOW, tries={name: [True] * 4 for name in ("old", "fresh")},
                 facts={"old": {"value": "good", "at": 0}, "fresh": {"value": "good", "at": NOW}})
    mind = MentalState()
    mind.startup(False, {"needs": {**CALM, "boredom": 0.7, "thirst": 0.7}})
    InnerLife(home, state).tick(0.5, mind)
    return state["decision"]


class SurerPlans(unittest.TestCase):
    def test_between_close_plans_she_takes_the_surer_one_and_says_so(self):
        decision = decide(0.92, 0.9)
        first, second = decision["plans"][:2]
        self.assertEqual(decision["action"], "fresh")
        self.assertLess(first["score"], second["score"])
        self.assertLessEqual(second["score"] - first["score"], plan.CLOSE)
        self.assertLess(first["spread"], second["spread"])
        self.assertIn("close behind the plan to old", decision["reason"])
        self.assertIn("and she is surer of it.", decision["reason"])

    def test_a_clearly_better_plan_is_taken_though_she_is_less_sure(self):
        decision = decide(1.3, 0.9)
        self.assertEqual(decision["action"], "old")
        self.assertIn("ahead of the plan to fresh", decision["reason"])
        self.assertIn("and she is less sure of it.", decision["reason"])

    def test_actions_that_often_failed_make_a_plan_less_sure(self):
        home = load_home()
        mind = MentalState()
        mind.startup(False, {"needs": {**CALM, "boredom": 0.9}})
        spreads = []
        for tried in ([True] * 8, [True, False] * 4):
            state = store.initial_state(home)
            state["tries"] = {action: tried for action in home["actions"]}
            life = InnerLife(home, state)
            row = next(r for r in life.rank(mind) if r["blocked"] is None)
            spreads.append(plan.play(home, state, mind, row, life._around())["spread"])
        self.assertLess(spreads[0], spreads[1])


if __name__ == "__main__":
    unittest.main()
