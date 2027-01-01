# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Real home ticks and seat data; only the fixture events and body are simulated."""
import json
from pathlib import Path
import unittest

from modules.inner_world.home import load_home
from modules.inner_world.life import DECIDE_EVERY, InnerLife
from modules.inner_world.store import initial_state
from modules.soul.mental_state.mental_state import MentalState
from prototypes.kde.presence import ActivitySession
from prototypes.kde.protocol import Event

SEAT = json.loads(Path(__file__).with_name('seat.json').read_text(encoding='utf-8'))
FRAME = Event('frame', 1, (80, 150, 360, 220))
MOVED = Event('frame', 1, (100, 160, 360, 220))


class Body:
    def __init__(self):
        self.calls = []
        self.pin = None
        self.damage = {}

    def send(self, op, ledge):
        self.calls.append((op, ledge))
        if op == 'release':
            target, self.pin = self.pin, None
            receipt = dict(op=op, status='completed', ledgeId=target)
        else:
            self.pin = ledge['id']
            receipt = dict(op=op, status='completed', ledgeId=self.pin,
                           contact=dict(x=ledge['x'] + ledge['width'] / 2, y=ledge['y'], z=0))
        return receipt | self.damage.get(op, {})


class ActivitySessionTest(unittest.TestCase):
    def setup_session(self, *, thirst=0, quiet=False):
        home = load_home()
        # Keep real home data for two competing rest-drive actions. The fixture
        # supplies needs and drives, not an activity, plan, receipt or choice.
        home['actions'] = {key: home['actions'][key] for key in ('nap', 'make_tea')}
        self.state = initial_state(home)
        self.mind = MentalState()
        self.mind.needs.from_dict(dict.fromkeys(self.mind.needs.to_dict(), 0.0))
        self.mind.needs.from_dict(dict(thirst=thirst, fatigue=0 if quiet else .15,
                                       boredom=0 if quiet else .4))
        self.mind.drives.from_dict(dict(rest=0 if quiet else .6, social=0, explore=0, focus=0))
        self.body = Body()
        self.session = ActivitySession(InnerLife(home, self.state), self.mind, self.body.send)
        self.support = self.state['objects'][SEAT['object']]

    def step(self, count):
        for _ in range(count):
            self.session.tick(1)

    def start_seat(self):
        self.session.update(FRAME)
        self.assertTrue(self.support['available'])
        self.assertFalse(self.state['activity'])
        self.assertIsNone(self.state['decision'])
        self.assertEqual(self.state['world_seconds'], 0)
        self.assertEqual(self.body.calls, [])
        self.step(1)
        self.assertEqual(self.state['activity']['action'], SEAT['id'])
        self.assertEqual(self.state['activity']['progress'], 0)
        self.assertTrue(self.session.contact)
        self.assertEqual(self.body.pin, 1)

    def assert_no_seat_outcome(self, needs):
        self.assertFalse(self.session.contact)
        self.assertNotEqual((self.state['activity'] or {}).get('action'), SEAT['id'])
        self.assertNotIn(SEAT['id'], self.state['last_done'])
        self.assertNotIn(SEAT['id'], self.state['tries'])
        self.assertFalse(any(row['action'] == SEAT['id'] for row in self.state['history']))
        self.assertEqual(self.mind.needs.to_dict(), needs)

    def test_confirmed_rest_releases_and_life_makes_tea_next(self):
        self.setup_session()
        self.start_seat()
        self.session.update(MOVED)
        self.session.update(MOVED)
        self.assertTrue(self.session.contact)
        self.assertEqual(self.state['world_seconds'], 1)
        self.step(SEAT['seconds'] - 1)
        self.assertTrue(self.session.contact)
        self.assertEqual(self.state['history'], [])
        self.step(1)
        self.assertFalse(self.session.contact)
        self.assertTrue(self.support['available'])
        self.assertIsNone(self.body.pin)
        self.assertEqual(self.state['tries'][SEAT['id']], [True])
        self.assertEqual(self.state['last_done'][SEAT['id']], 1 + SEAT['seconds'])
        self.assertEqual(self.mind.needs.fatigue, 0)
        first = self.state['decision']['at']

        self.mind.needs.thirst = 1
        self.step(int(DECIDE_EVERY) + 1)
        self.assertGreater(self.state['decision']['at'], first)
        self.assertEqual(self.state['activity']['action'], 'make_tea')
        self.step(self.session.life.home['actions']['make_tea']['seconds'] + 10)
        self.assertEqual([(row['action'], row['succeeded']) for row in self.state['history']],
                         [(SEAT['id'], True), ('make_tea', True)])
        self.assertEqual(self.state['objects']['kettle']['cups'], 1)
        self.assertEqual([op for op, _ in self.body.calls], ['sit', 'follow', 'release'])
        self.assertIsNone(self.body.calls[-1][1])
        self.assertIsNone(self.state['asked'])

    def test_interruption_before_completion_discards_rest_and_life_continues(self):
        self.setup_session()
        self.start_seat()
        needs = self.mind.needs.to_dict()
        self.step(SEAT['seconds'] - 1)
        self.session.update(Event('hidden', 1))
        self.assertFalse(self.support['available'])
        self.assertIsNone(self.body.pin)
        self.assert_no_seat_outcome(needs)
        self.step(1)
        self.assertEqual(self.state['activity']['action'], 'nap')
        self.assert_no_seat_outcome(needs)

    def test_busy_with_tea_does_not_seat_even_if_geometry_changes(self):
        self.setup_session(thirst=1)
        self.step(1)
        activity = self.state['activity']
        self.assertEqual(activity['action'], 'make_tea')
        self.mind.needs.thirst = 0
        self.session.update(FRAME)
        self.session.update(MOVED)
        self.step(1)
        self.assertIs(self.state['activity'], activity)
        self.assertTrue(self.support['available'])
        self.assertFalse(self.session.contact)
        self.assertEqual(self.body.calls, [])

    def test_no_choice_remains_possible_across_decision_ticks(self):
        self.setup_session(quiet=True)
        self.session.update(FRAME)
        self.step(1)
        self.assertIsNone(self.state['decision']['action'])
        first = self.state['decision']['at']
        self.step(int(DECIDE_EVERY))
        self.assertGreater(self.state['decision']['at'], first)
        self.assertIsNone(self.state['decision']['action'])
        self.assertIsNone(self.state['activity'])
        self.assertEqual(self.body.calls, [])

    def test_invalid_replaced_and_retired_support_never_carries_a_pin(self):
        self.setup_session()
        self.start_seat()
        needs = self.mind.needs.to_dict()
        self.session.update(Event('frame', 1, (80, 150, 5, 220)))
        self.assertFalse(self.support['available'])
        self.assertIsNone(self.body.pin)
        self.assert_no_seat_outcome(needs)

        self.session.update(FRAME)
        self.step(1)
        self.assertEqual(self.body.pin, 1)
        self.session.update(Event('frame', 2, FRAME.rect))
        self.assertIsNone(self.body.pin)
        self.assert_no_seat_outcome(needs)
        self.session.update(FRAME)  # stale geometry cannot replace the new fixture
        self.step(1)
        self.assertEqual(self.body.pin, 2)

        self.session.update(Event('lost', 2))
        self.session.update(Event('frame', 2, FRAME.rect))
        self.assertFalse(self.support['available'])
        self.assertIsNone(self.body.pin)
        self.assert_no_seat_outcome(needs)
        self.assertEqual([op for op, _ in self.body.calls], ['sit', 'release'] * 3)

    def test_pause_releases_and_resume_requires_a_new_frame(self):
        self.setup_session()
        self.start_seat()
        self.step(2)
        needs = self.mind.needs.to_dict()
        self.session.pause()
        self.session.update(MOVED)
        self.session.tick(10000)
        self.assertEqual(self.state['world_seconds'], 3)
        self.assertFalse(self.support['available'])
        self.assertIsNone(self.body.pin)
        self.assert_no_seat_outcome(needs)
        self.session.resume()
        self.assertFalse(self.support['available'])
        self.session.update(MOVED)
        self.step(1)
        self.assertTrue(self.session.contact)
        self.assertEqual(self.state['activity']['progress'], 0)
        self.assertEqual([op for op, _ in self.body.calls], ['sit', 'release', 'sit'])

    def test_stop_halts_while_disconnected_home_keeps_time(self):
        for end in ('stop', 'disconnect'):
            with self.subTest(end=end):
                self.setup_session()
                self.start_seat()
                needs = self.mind.needs.to_dict()
                getattr(self.session, end)()
                self.session.update(MOVED)
                self.session.tick(10000)
                self.assert_no_seat_outcome(needs)
                self.assertFalse(self.support['available'])
                if end == 'stop':
                    self.assertEqual(self.state['world_seconds'], 1)
                    self.assertIsNone(self.body.pin)
                    self.assertEqual([op for op, _ in self.body.calls], ['sit', 'release'])
                else:
                    self.assertEqual(self.state['world_seconds'], 2)
                    self.assertEqual(self.state['activity']['action'], 'nap')
                    self.assertEqual([op for op, _ in self.body.calls], ['sit'])

    def test_fake_contact_and_release_receipts_fail_closed(self):
        for op, damage in (('sit', {'ledgeId': True}), ('sit', {'op': 'follow'}),
                           ('sit', {'status': 'unsupported'}), ('sit', {'contact': None}),
                           ('sit', {'contact': dict(x=2.6, y=-1.5, z=float('nan'))}),
                           ('follow', {'contact': dict(x=2.6, y=-1.5, z=0)}),
                           ('release', {'ledgeId': 2})):
            with self.subTest(op=op, damage=damage):
                self.setup_session()
                needs = self.mind.needs.to_dict()
                self.body.damage[op] = damage
                self.session.update(FRAME)
                self.step(1)
                if op != 'sit':
                    self.assertTrue(self.session.contact)
                    if op == 'follow':
                        self.session.update(MOVED)
                    else:
                        self.session.pause()
                        self.session.resume()
                        self.session.update(MOVED)
                self.assertFalse(self.support['available'])
                self.assertIsNone(self.body.pin)
                self.assertEqual(self.body.calls[-1], ('release', None))
                self.assert_no_seat_outcome(needs)


if __name__ == '__main__':
    unittest.main()
