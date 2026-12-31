"""#132: confidence in what she knows, short plans in a copy of what she believes, and asking."""
import unittest

from modules.inner_world import report, store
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


if __name__ == "__main__":
    unittest.main()
