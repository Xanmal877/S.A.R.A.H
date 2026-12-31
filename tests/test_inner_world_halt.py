"""#91: a stop or a pause saves her home at once, so `sarah_ctl.py world` shows
where she halted instead of a save up to 30 seconds old."""
import os
import tempfile
import unittest
from unittest.mock import patch

from modules import operator_stop
from modules.inner_world import store
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.soul.mental_state.mental_state import MentalState


class HaltIsSaved(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.now = 0.0
        self.mind = MentalState()
        self.mind.startup(False, {})
        self.world = LiveWorld("sarah", load_home(), clock=lambda: self.now)

    def ticks(self, count):
        for _ in range(count):
            self.now += 1.0
            self.world.tick(self.mind)

    def on_disk(self):
        return store.saved("sarah")["world_seconds"]

    def check_halt(self):
        reached = self.world.life.state["world_seconds"]
        self.ticks(1)
        self.assertEqual(self.on_disk(), reached)
        self.ticks(40)
        self.world.save()
        self.assertEqual(self.on_disk(), reached)

    def test_an_operator_stop(self):
        self.ticks(20)
        self.assertGreater(self.world.life.state["world_seconds"], self.on_disk())
        with patch.object(operator_stop, "is_stopped", return_value=True):
            self.check_halt()
        self.ticks(5)
        self.assertGreater(self.world.life.state["world_seconds"], self.on_disk())

    def test_a_pause(self):
        self.ticks(20)
        reached = self.world.life.state["world_seconds"]
        self.assertGreater(reached, self.on_disk())
        store.set_paused("sarah", True)
        self.check_halt()
        self.assertEqual(self.on_disk(), reached)


if __name__ == "__main__":
    unittest.main()
