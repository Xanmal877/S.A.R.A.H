"""Luna review SA-1/SA-2. A readable but damaged mental-state save (text where
a number belongs, NaN, a key naming a method) used to crash startup with
TypeError; the robot body's action history grew by one record every tick."""
import json
import unittest

from modules.robotics import MockTransport, RoboticsHardware
from modules.robotics.hardware import BodyStateAdapter
from modules.soul.mental_state.mental_state import MentalState

DAMAGED = {
    "needs": {"morale": "bad", "hunger": float("nan"), "thirst": float("inf"), "fatigue": True,
              "pain": 0.25, "startup": 5, "TICK_RATES": {"hunger": "x"}, "unknown": 1.0},
    "drives": "not a dict",
    "mbti": {"energy": "high", "mind": 70},
    "enneagram": {"type": 5, "values": []},
}


class DamagedMentalState(unittest.TestCase):
    def test_bad_fields_keep_their_defaults(self):
        state = MentalState()
        state.startup(False, json.loads(json.dumps(DAMAGED)))
        needs = state.needs
        self.assertEqual((needs.morale, needs.hunger, needs.thirst, needs.fatigue, needs.pain),
                         (0.5, 0.5, 0.5, 0.5, 0.25))
        self.assertNotIn("unknown", vars(needs))
        self.assertEqual((state.mbti.energy, state.mbti.mind), (50, 70))
        self.assertEqual(state.enneagram.to_dict(), {"type": "NONE", "values": {}})
        state.tick(1.0)
        self.assertTrue(all(isinstance(v, float) and v == v for v in needs.to_dict().values()))
        json.dumps(state.to_dict(), allow_nan=False)

    def test_a_good_save_round_trips(self):
        first = MentalState()
        first.startup(False, {})
        first.needs.hunger = 0.9
        second = MentalState()
        second.startup(False, first.to_dict())
        self.assertEqual(second.needs.hunger, 0.9)


class BodyHistory(unittest.TestCase):
    def test_action_history_stays_bounded(self):
        adapter = BodyStateAdapter(RoboticsHardware(MockTransport({"GET_DISTANCE": "DISTANCE|50"})))
        for _ in range(1000):
            adapter.set_intent("idle")
            adapter.execute_action()
        self.assertEqual(len(adapter.action_history), 200)


if __name__ == "__main__":
    unittest.main()
