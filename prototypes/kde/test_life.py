"""No desktop, model, node process or persisted state. Run from the repository root."""
import unittest

from prototypes.kde.presence import Trial
from prototypes.kde.protocol import Event

FRAME = Event('frame', 1, (80, 150, 360, 220))


class LifeTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def measure(self, op, ledge):
        self.calls.append(op)
        if ledge is None:
            return dict(op=op, status='lost-support', ledgeId=1)
        return dict(op=op, status='completed', ledgeId=1,
                    contact=dict(x=ledge['x'] + ledge['width']/2, y=ledge['y'], z=0))

    def test_opportunity_is_optional_and_lost_contact_is_not_success(self):
        for thirst in (1, 0):
            trial = Trial(thirst, self.measure)
            trial.update(FRAME)
            self.assertFalse(trial.state['asked'])
            self.assertEqual(trial.contact, not thirst)
            trial.update(Event('lost', 8))
            self.assertEqual(trial.contact, not thirst)
            trial.update(Event('hidden', 1))
            trial.update(FRAME)
            self.assertFalse(trial.contact)
            self.assertFalse(trial.state['history'])
            self.assertNotIn('window_seat', trial.state['last_done'])
            if thirst:
                self.assertEqual(trial.state['activity']['action'], 'make_tea')
                self.assertFalse(self.calls)
        self.assertEqual(self.calls, ['sit', 'follow'])

    def test_recent_visit_changes_choice(self):
        trial = Trial(0, self.measure)
        trial.state['last_done']['window_seat'] = 0
        trial.update(FRAME)
        self.assertFalse(self.calls)

    def test_stale_or_unconfirmed_contact_cannot_count(self):
        for receipt in ({}, {'op': 'sit', 'status': 'unsupported'},
                        dict(op='sit', status='completed', ledgeId=1, contact=dict(x=0, y=0, z=0)),
                        dict(op='sit', status='completed', ledgeId=9, contact=dict(x=2.6, y=-1.5, z=0))):
            trial = Trial(0, lambda *_: receipt)
            trial.update(FRAME)
            self.assertFalse(trial.contact)
            self.assertFalse(trial.state['activity'])
            self.assertFalse(trial.state['history'])

    def test_already_occupied_or_paused(self):
        trial = Trial(1, self.measure)
        trial.life.tick(.1, trial.mind)
        trial.mind.needs.thirst = 0
        trial.update(FRAME)
        self.assertEqual(trial.state['activity']['action'], 'make_tea')
        trial = Trial(0, self.measure)
        trial.state['paused'] = True
        trial.update(FRAME)
        self.assertFalse(self.calls)

    def test_no_seat_on_a_sliver(self):
        trial = Trial(0, self.measure)
        trial.update(Event('frame', 1, (0, 0, 5, 20)))
        self.assertFalse(self.calls)

    def test_seat_lost_when_replaced(self):
        trial = Trial(0, self.measure)
        trial.update(FRAME)
        trial.update(Event('frame', 2, FRAME.rect))
        self.assertFalse(trial.contact)
        self.assertEqual(self.calls, ['sit', 'follow'])


if __name__ == '__main__':
    unittest.main()
