"""Optional integration check: uses the locally installed Three dependency."""
import unittest

from modules.bodies import registry
from prototypes.kde.presence import Trial
from prototypes.kde.protocol import Event
from prototypes.kde.rig import fixture_rig


class BodyLoss(unittest.TestCase):
    def test_disconnecting_while_seated_does_not_end_the_home_or_complete_rest(self):
        before = registry.of('sarah')
        with fixture_rig() as send:
            trial = Trial(0, send)
            trial.update(Event('frame', 1, (150, 220, 360, 240)))
            self.assertEqual(len(registry.of('sarah')), len(before) + 1)
            self.assertTrue(trial.contact)
        self.assertEqual(registry.of('sarah'), before)
        trial.update(Event('frame', 1, (200, 220, 360, 240)))
        self.assertFalse(trial.contact)
        trial.life.tick(1, trial.mind)
        self.assertNotEqual(trial.state['activity']['action'], 'window_seat')
        self.assertGreater(trial.state['world_seconds'], 1)
        self.assertEqual(trial.state['history'], [])

    def test_removing_the_body_does_not_interrupt_an_unrelated_activity(self):
        with fixture_rig() as send:
            trial = Trial(1, send)
            trial.update(Event('frame', 1, (150, 220, 360, 240)))
        trial.disconnect()
        self.assertFalse(trial.support['available'])
        trial.life.tick(1, trial.mind)
        self.assertEqual(trial.state['activity']['action'], 'make_tea')
        self.assertEqual(trial.receipts, [])


if __name__ == '__main__':
    unittest.main()
