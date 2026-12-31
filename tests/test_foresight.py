"""#132: confidence in what she knows, short plans in a copy of what she believes, and asking."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.inner_world import plan, report, store
from modules.inner_world.choice import chosen
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.world import confidence, current_facts, weather_at
from modules.soul.mental_state.mental_state import MentalState

CALM = {"hunger": 0.05, "thirst": 0.05, "fatigue": 0.2, "boredom": 0.0, "loneliness": 0.0}
SARAH = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}


def mind(**needs):
    result = MentalState()
    for name, value in SARAH.items():
        setattr(result.mbti, name, value)
    result.startup(False, {"needs": {**CALM, **needs}})
    return result


class Confidence(unittest.TestCase):
    def setUp(self):
        self.home = load_home()
        self.facts = {"sky": {"value": "covered", "at": 100.0}, "shelf": {"value": "finished", "at": 100.0}}

    def test_seen_now_is_certain_and_it_falls_with_time_at_its_own_pace(self):
        def sure(key, later):
            return confidence(self.home, self.facts, key, 100.0 + later)
        self.assertEqual((sure("sky", 0), sure("shelf", 0), sure("sky", 3600)), (1.0, 1.0, 0.5))
        self.assertGreater(sure("shelf", 3600), sure("sky", 3600))

    def test_a_surprise_lowers_it_and_she_stops_relying_on_it_sooner(self):
        self.assertEqual(confidence(self.home, self.facts, "sky", 2100.0, {"sky": 1}),
                         confidence(self.home, self.facts, "sky", 4100.0))
        self.assertIn("sky", current_facts(self.home, self.facts, 2100.0))
        self.assertNotIn("sky", current_facts(self.home, self.facts, 2100.0, {"sky": 1}))

    def test_a_surprising_outcome_is_remembered_for_that_kind_of_thing(self):
        state = store.initial_state(self.home)
        seed = next(s for s in range(100) if weather_at(self.home, s, 900) != "clear")
        state.update(position=[8, 0], tries={"stargaze": [True] * 6}, seed=seed, activity={
            "action": "stargaze", "phase": "doing", "walked": 0.0, "progress": 0.0, "started": 0.0,
            "reason": "test", "numbers": {}})
        InnerLife(self.home, state).tick(900, mind(boredom=0.8))
        self.assertEqual(state["doubt"], {"sky": 1})
        self.assertEqual(store.clean(state, self.home)["doubt"], {"sky": 1})
        self.assertIn("confidence 1.00", "\n".join(report.operator_view(self.home, state)))


def decide(home, state_of_mind, **changes):
    state = store.initial_state(home)
    state.update(changes)
    life = InnerLife(home, state)
    life.tick(0.5, state_of_mind)
    return life


def small_home():
    """Sitting is the stronger pull now; only a posted letter can bring a reply worth far more."""
    def thing(name, need, amount, cell, state=None, when=None, changes=None):
        return {"id": name, "cell": [cell, 0], "state": state or {}, "name": name, "actions": [{
            "id": name, "label": name, "drive": "focus", "eases": {need: amount}, "seconds": 60,
            "when": when or {}, "outcomes": [
                {"if": {}, "succeeded": True, "notices": name, "changes": changes or {}}]}]}
    return {"schema_version": 1, "clock_start": 0, "start": [5, 0], "facts": {}, "renewals": [],
            "weather": {"period_seconds": 3600, "kinds": ["clear"]},
            "grid": {"width": 9, "height": 1, "walls": []},
            "objects": [thing("sit", "boredom", 1.0, 6),
                        thing("post", "thirst", 0.55, 4, {"sent": False}, changes={"post.sent": True}),
                        thing("reply", "loneliness", 1.8, 3, when={"post.sent": True})]}


class ThinkingAhead(unittest.TestCase):
    def test_a_weaker_step_that_opens_something_better_beats_the_greedy_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "home.json")
            path.write_text(json.dumps(small_home()))
            home = load_home(path)
        life = decide(home, mind(boredom=0.62, loneliness=0.8, thirst=0.8))
        self.assertEqual(chosen(life.rank(mind(boredom=0.62, loneliness=0.8, thirst=0.8)))["id"], "sit")
        decision = life.state["decision"]
        self.assertEqual(decision["action"], "post")
        self.assertEqual(life.state["plan"][0], "reply")
        self.assertIn("She thought ahead: the plan to post, then reply", decision["reason"])
        self.assertIn("ahead of the plan to sit", decision["reason"])

    def test_what_she_cannot_know_changes_no_plan(self):
        home = load_home()
        dry = [s for s in range(400) if weather_at(home, s, 0) == "clear"]
        later = [weather_at(home, s, 3600) for s in dry]
        seeds = dry[later.index("clear")], dry[later.index("raining")]
        hidden = json.loads(json.dumps(home["state"]))
        hidden["bookshelf"]["read"] = 12
        hidden["garden"]["seeds"] = 9
        first = decide(home, mind(boredom=0.9, loneliness=0.6), seed=seeds[0])
        second = decide(home, mind(boredom=0.9, loneliness=0.6), seed=seeds[1], objects=hidden)
        self.assertEqual(first.state["decision"]["plans"], second.state["decision"]["plans"])

    def test_planning_touches_nothing_and_is_the_same_twice(self):
        home, state_of_mind = load_home(), mind(boredom=0.9, loneliness=0.7)
        state = store.initial_state(home)
        life = InnerLife(home, state)
        ranked, around = life.rank(state_of_mind), life._around()
        before = json.dumps(state), state_of_mind.to_dict()
        plans = plan.think(home, state, state_of_mind, ranked, around)
        self.assertEqual(plans, plan.think(home, state, state_of_mind, ranked, around))
        self.assertEqual((json.dumps(state), state_of_mind.to_dict()), before)

    def test_a_decision_plays_a_bounded_number_of_steps_and_only_when_she_decides(self):
        life = decide(load_home(), mind(boredom=0.9, loneliness=0.7, thirst=0.8))
        decision = life.state["decision"]
        self.assertTrue(1 < len(decision["plans"]) <= plan.PLANS)
        self.assertTrue(all(len(p["steps"]) <= plan.DEPTH for p in decision["plans"]))
        self.assertLessEqual(decision["played"], plan.PLANS * plan.DEPTH)
        with patch.object(plan, "think", side_effect=AssertionError("thought while busy")):
            life.tick(30, mind())

    def test_the_plan_is_dropped_when_she_finds_something_else(self):
        for read, kept in ((0, ["nap"]), (12, [])):
            with self.subTest(read=read):
                home = load_home()
                state = store.initial_state(home)
                state["objects"]["bookshelf"]["read"] = read
                state.update(position=[0, 0], plan=["nap"], activity={
                    "action": "read_book", "phase": "doing", "walked": 0.0, "progress": 0.0,
                    "started": 0.0, "reason": "test", "numbers": {}})
                InnerLife(home, state).tick(900, mind())
                self.assertEqual(state["plan"], kept)


if __name__ == "__main__":
    unittest.main()
