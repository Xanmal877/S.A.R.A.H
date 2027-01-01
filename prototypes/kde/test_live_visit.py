# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#175: one LiveWorld clock and real throwaway saves; only body receipts are faked."""
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules import operator_stop
from modules.inner_world import store
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.soul.mental_state.mental_state import MentalState
from prototypes.kde.presence import ActivitySession
from prototypes.kde.protocol import Event

WALK, SEAT = 'desktop_walk', 'window_seat'
BODY_ACTIONS = {WALK, SEAT}
BODY_OBJECTS = {'walkway', 'support'}
FRAME = Event('frame', 17, (80, 150, 360, 220))
HZ = 12


class Body:
    """The isolated host's replies after it consumes a walk sample or seat contact."""

    def __init__(self):
        self.calls = []
        self.pin = None
        self.fail_leave = False

    def __call__(self, op, payload):
        self.calls.append((op, payload))
        if op == 'walk':
            step = payload['step']
            return dict(op=op, status='completed', id=payload['id'], step=step,
                        distance=step / 20, grounded=True)
        if op == 'leave':
            if self.fail_leave:
                raise BrokenPipeError('peer vanished before departure acknowledgement')
            return dict(op=op, status='completed', id=payload['id'])
        if op == 'release':
            pin, self.pin = self.pin, None
            return dict(op=op, status='completed', ledgeId=pin)
        self.pin = payload['id']
        return dict(op=op, status='completed', ledgeId=self.pin,
                    contact=dict(x=payload['x'] + payload['width'] / 2, y=payload['y'], z=0))


class LiveVisitTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'HOME': root, 'SARAH_STATE_DIR': root}))
        self.frame = 0
        self.mind = MentalState()
        self.mind.needs.from_dict(dict.fromkeys(self.mind.needs.to_dict(), 0.0))
        self.mind.needs.from_dict(dict(fatigue=.15, boredom=.4))
        self.mind.drives.from_dict(dict(rest=.6, social=0, explore=0, focus=0))
        self.mind.mbti.from_dict(dict(energy=80))

    def open_world(self, character='visit'):
        self.character = character
        self.outcomes = []
        home = load_home()
        # Leave the real actions, but only two home competitors for this scenario.
        home['actions'] = {key: home['actions'][key] for key in ('nap', 'make_tea')}
        self.world = LiveWorld(character, home, clock=lambda: self.frame / HZ,
                               on_outcome=lambda action, result: self.outcomes.append(
                                   (action['id'], result['succeeded'])))
        self.state = self.world.life.state

    def attach(self):
        self.body = Body()
        self.session = ActivitySession(self.world.life, self.mind, self.body)
        # On the old revision let the ordinary tick run; the observable failure
        # is an unsupervised body activity in the save, not a missing method.
        attach = getattr(self.world, 'attach_session', None)
        if attach is not None:
            attach(self.session)
            self.addCleanup(self.world.detach_session)

    def step(self, count=1):
        for _ in range(count):
            self.frame += 1
            self.world.tick(self.mind)

    def disk_without_grant(self):
        raw = store.saved(self.character)
        self.assertFalse(BODY_OBJECTS.intersection(raw['objects']))
        self.assertFalse(BODY_ACTIONS.intersection(raw['plan']))
        self.assertNotIn((raw['activity'] or {}).get('action'), BODY_ACTIONS)
        decision = raw['decision'] or {}
        self.assertNotIn(decision.get('action'), BODY_ACTIONS)
        self.assertFalse(any(row['id'] in BODY_ACTIONS for row in decision.get('ranked', [])))
        self.assertFalse(any(BODY_ACTIONS.intersection(row['steps']) for row in decision.get('plans', [])))
        return raw

    def completed_samples(self):
        self.session.set_walkway(True)
        self.assertEqual(self.body.calls, [])
        self.step(2)  # Initial clock sample, then the first actual home tick.
        self.disk_without_grant()  # The decision's automatic save, before any explicit save.
        self.assertAlmostEqual(self.state['world_seconds'], 1 / HZ)
        self.step(48)
        _, first = self.body.calls[0]
        visit = first['id']
        self.assertEqual(self.body.calls, [('walk', {'id': visit, 'step': i}) for i in range(49)])
        self.assertEqual(self.state['activity']['action'], WALK)
        self.assertEqual(self.outcomes, [], 'painting the final step is not an outcome')
        self.assertAlmostEqual(self.state['world_seconds'], 48 / HZ)
        return visit

    def test_one_walk_outcome_and_no_grant_after_restart_or_reattach(self):
        self.open_world()
        self.attach()
        visit = self.completed_samples()
        self.world.save()
        self.disk_without_grant()
        self.assertTrue(self.state['objects']['walkway']['available'])
        self.step()
        self.assertEqual(self.body.calls[-1], ('leave', {'id': visit}))
        self.assertEqual(self.outcomes, [(WALK, True)])
        self.assertAlmostEqual(self.state['world_seconds'], 49 / HZ)
        raw = self.disk_without_grant()  # Saved while the verified final tick still held confirmation.
        self.assertEqual([(row['action'], row['succeeded']) for row in raw['history']], [(WALK, True)])
        self.world.detach_session()
        self.attach()  # A new session on the same life gets no old offer either.
        self.assertFalse(self.state['objects']['walkway']['available'])
        self.assertFalse(self.state['objects']['support']['available'])
        self.step()
        self.assertEqual(self.body.calls, [])
        self.world.detach_session()
        self.world.save()
        self.open_world()
        self.assertFalse(BODY_OBJECTS.intersection(self.state['objects']))
        self.assertFalse(BODY_ACTIONS.intersection(self.world.life.home['actions']))
        self.assertEqual(self.state['history'], raw['history'])
        self.attach()  # No offer on the new transport, despite the earned history.
        store.ask(self.character, 'make_tea')
        self.step(36)
        self.assertEqual(self.state['activity']['action'], 'make_tea')
        self.assertGreater(self.state['activity']['progress'], 0)
        self.assertEqual(self.body.calls, [])
        self.assertEqual(self.outcomes, [])
        self.disk_without_grant()

    def test_cancellation_at_final_sample_never_earns_an_outcome(self):
        for end in ('stop', 'pause', 'detach', 'pipe', 'disk'):
            with self.subTest(end=end):
                self.open_world(end)
                self.attach()
                visit = self.completed_samples()
                at = self.state['world_seconds']
                if end == 'stop':
                    operator_stop.stop('isolated visit test')
                    self.addCleanup(operator_stop.resume)
                elif end == 'pause':
                    store.set_paused(self.character, True)
                elif end == 'detach':
                    self.world.detach_session()
                elif end == 'pipe':
                    self.body.fail_leave = True
                elif end == 'disk':
                    with patch.object(store, 'save_state', side_effect=OSError('fixture disk failure')):
                        with self.assertLogs('inner_world', 'WARNING'):
                            self.world.save()
                self.step()
                self.assertEqual(self.body.calls[49:], [('leave', {'id': visit})])
                self.assertEqual(self.outcomes, [])
                self.assertNotIn(WALK, self.state['last_done'])
                self.assertNotIn(WALK, self.state['tries'])
                self.assertFalse(self.state['objects'].get('walkway', {}).get('available'))
                if end in ('stop', 'pause'):
                    self.assertEqual(self.state['world_seconds'], at)
                    self.assertEqual(self.disk_without_grant()['world_seconds'], at)
                if end == 'stop':
                    operator_stop.resume()
                if end == 'pause':
                    store.set_paused(self.character, False)
                store.ask(self.character, 'make_tea')
                self.step(36)
                self.assertEqual(self.state['activity']['action'], 'make_tea')
                self.assertGreater(self.state['activity']['progress'], 0)
                self.assertEqual(len(self.body.calls), 50)
                self.assertEqual(self.disk_without_grant()['history'], [])
                self.world.detach_session()
                self.assertFalse(BODY_OBJECTS.intersection(self.state['objects']))
                self.assertFalse(BODY_ACTIONS.intersection(self.world.life.home['actions']))

    def test_save_projects_active_seat_then_pause_merges_new_request(self):
        self.open_world()
        self.attach()
        self.session.update(FRAME)
        self.step(2)
        self.assertTrue(self.session.contact)
        self.assertEqual(self.state['activity']['action'], SEAT)
        self.session.set_walkway(True)
        self.world.save()
        self.disk_without_grant()
        self.assertEqual(self.body.pin, FRAME.target)

        store.set_paused(self.character, True)
        store.ask(self.character, 'make_tea', 'Fresh request.', after=('nap',))
        self.world.save()  # No tick in between: exercise the merge under the save lock.
        raw = self.disk_without_grant()
        self.assertTrue(raw['paused'])
        self.assertTrue(self.state['paused'])
        self.assertEqual(self.state['asked'], raw['asked'])
        self.assertIsNone(self.body.pin)
        self.assertIsNone(self.state['activity'])
        self.assertFalse(self.state['objects']['walkway']['available'])
        self.step()
        store.set_paused(self.character, False)
        self.step(36)
        activity = self.state['activity']
        progress = activity['progress']
        self.assertGreater(progress, 0)
        self.assertEqual(activity['action'], 'make_tea')
        self.assertEqual(self.state['answered'], raw['asked']['seq'])
        self.assertEqual(self.state['plan'], ['nap'])
        self.assertTrue(self.state['promised'])
        self.world.detach_session()
        self.step()
        self.assertIs(self.state['activity'], activity)
        self.assertAlmostEqual(activity['progress'], progress + 1 / HZ)
        self.world.save()
        ordinary = self.disk_without_grant()
        self.open_world()
        self.assertEqual(self.state['activity'], ordinary['activity'])
        self.assertEqual(self.state['plan'], ['nap'])

    def test_attachment_checks_life_exclusivity_and_tick_mind(self):
        self.open_world('other')
        self.attach()
        foreign = self.session
        self.open_world()
        with self.assertRaises(ValueError):
            self.world.attach_session(foreign)
        self.attach()
        with self.assertRaises(RuntimeError):
            self.world.attach_session(self.session)
        with self.assertRaises(ValueError):
            self.world.tick(MentalState())
        self.assertEqual(self.state['world_seconds'], 0)
        self.assertEqual(self.body.calls, [])
        self.completed_samples()  # Rejected calls did not alter the accepted session.
