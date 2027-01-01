"""Private #175 regression: the peer represents GTK after it consumes the frame."""
import unittest

from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.store import initial_state
from prototypes.kde.presence import ActivitySession, fixture_mind
from prototypes.kde.protocol import Event


DT = 1 / 12
WALK = 'desktop_walk'


class Peer:
    def __init__(self):
        self.calls = []
        self.alive = True
        self.reply = lambda receipt: receipt

    def there(self):
        return self.alive

    def __call__(self, op, ledge):
        self.calls.append((op, ledge))
        receipt = dict(op=op, status='completed', id=ledge['id'])
        if op == 'walk':
            step = ledge['step']
            receipt.update(step=step, distance=step / 20, grounded=True)
        return self.reply(receipt)


def fixture(thirst=0, *, enabled=True):
    home = load_home()
    state = initial_state(home)
    mind = fixture_mind(thirst)
    peer = Peer()
    session = ActivitySession(InnerLife(home, state), mind, peer)
    # The same regression on the unchanged base should fail on missing attendance,
    # not on calling a method that did not exist yet.
    offer = getattr(session, 'set_walkway', None)
    if enabled and offer is not None:
        offer(True)
    return session, state, mind, peer


class WalkTest(unittest.TestCase):
    def assert_unearned(self, state):
        self.assertFalse(any(row['action'] == WALK for row in state['history']))
        self.assertNotIn(WALK, state['last_done'])
        self.assertNotIn(WALK, state['tries'])

    def assert_walk_frames(self, session, peer, count):
        for step in range(count):
            session.tick(DT)
            self.assertEqual(len(peer.calls), step + 1, f'one command on step {step}')
            if step == 0:
                visit = peer.calls[0][1]['id']
                self.assertIs(type(visit), int)
                self.assertGreater(visit, 0)
            self.assertEqual(peer.calls[-1], ('walk', {'id': visit, 'step': step}))
        return visit

    def assert_home_continues(self, session, state, mind, peer):
        calls = peer.calls[:]
        mind.needs.thirst = 1
        for _ in range(2000):
            session.tick(1)
            if state['history']:
                break
        self.assertTrue(state['history'], 'home produced no outcome')
        self.assertEqual(peer.calls, calls)
        self.assert_unearned(state)

    def test_appears_walks_and_leaves_without_events_or_a_turn(self):
        session, state, mind, peer = fixture()
        home_position = state['position'][:]
        self.assertEqual(peer.calls, [], 'offering the output must not start attendance')
        traits = dict(energy=80, mind=85, nature=15, tactics=25, identity=95)
        self.assertEqual({key: getattr(mind.mbti, key) for key in traits}, traits)
        visit = self.assert_walk_frames(session, peer, 49)
        self.assertEqual(state['decision']['action'], WALK)
        self.assert_unearned(state)
        self.assertEqual(mind.needs.boredom, .4)
        session.tick(DT)
        self.assertEqual(peer.calls[49:], [('leave', {'id': visit})])
        self.assertEqual([(row['action'], row['succeeded']) for row in state['history']], [(WALK, True)])
        self.assertEqual(state['tries'][WALK], [True])
        self.assertLess(mind.needs.boredom, .4)
        self.assertEqual(state['position'], home_position)
        self.assertIsNone(state['asked'])
        self.assertFalse(session.contact)

    def test_no_attendance_with_no_offer_or_pressing_thirst(self):
        for enabled, thirst in ((False, 0), (True, 1)):
            with self.subTest(enabled=enabled, thirst=thirst):
                session, state, _, peer = fixture(thirst, enabled=enabled)
                for _ in range(2000):
                    session.tick(1)
                    if state['history']:
                        break
                self.assertTrue(state['history'], 'home produced no outcome')
                if thirst:
                    self.assertIn(state['history'][0]['action'], ('make_tea', 'pick_apple'))
                self.assertEqual(peer.calls, [])
                self.assert_unearned(state)

    def test_window_frames_do_not_replace_an_active_walk(self):
        session, state, _, peer = fixture()
        visit = self.assert_walk_frames(session, peer, 1)
        session.update(Event('frame', 7, (100, 300, 150, 80)))
        session.update(Event('lost', 7))
        session.update(Event('frame', 8, (120, 300, 150, 80)))
        self.assertEqual(len(peer.calls), 1)
        session.tick(DT)
        self.assertEqual(peer.calls[1:], [('walk', {'id': visit, 'step': 1})])
        self.assertFalse(session.contact)
        self.assertEqual(state['activity']['action'], WALK)

    def test_receipt_from_previous_visit_cannot_start_a_new_visit(self):
        session, state, mind, peer = fixture()
        previous = self.assert_walk_frames(session, peer, 1)
        session.set_walkway(False)
        peer.reply = lambda receipt: dict(receipt, id=previous) if receipt['op'] == 'walk' else receipt
        session.set_walkway(True)
        session.tick(DT)
        op, payload = peer.calls[2]
        self.assertEqual((op, payload['step']), ('walk', 0))
        self.assertGreater(payload['id'], previous)
        self.assertEqual(peer.calls[3:], [('leave', {'id': payload['id']})])
        self.assert_home_continues(session, state, mind, peer)

    def test_bad_final_samples_hide_without_credit(self):
        for changes in (None, {'status': 'unsupported'}, {'op': 'sit'}, {'step': 47},
                        {'step': 48.0}, {'distance': 2.4002}, {'distance': float('nan')},
                        {'grounded': False}, {'grounded': 1}):
            with self.subTest(changes=changes):
                session, state, mind, peer = fixture()
                visit = self.assert_walk_frames(session, peer, 48)
                peer.reply = lambda receipt: receipt if receipt['op'] == 'leave' else (
                    None if changes is None else dict(receipt, **changes))
                session.tick(DT)
                self.assertEqual(peer.calls[48:], [('walk', {'id': visit, 'step': 48}), ('leave', {'id': visit})])
                self.assert_home_continues(session, state, mind, peer)

    def test_leave_must_be_confirmed_without_a_frame(self):
        for changes in (None, {'id': -1}, {'status': 'unsupported'}, {'frame': None}):
            with self.subTest(changes=changes):
                session, state, mind, peer = fixture()
                visit = self.assert_walk_frames(session, peer, 49)
                peer.reply = lambda receipt: None if changes is None else dict(receipt, **changes)
                session.tick(DT)
                self.assertEqual(peer.calls[49:], [('leave', {'id': visit})])
                self.assert_home_continues(session, state, mind, peer)

    def test_revoke_pause_and_stop_discard_even_a_painted_final_step(self):
        for control in ('revoke', 'pause', 'stop'):
            with self.subTest(control=control):
                session, state, mind, peer = fixture()
                visit = self.assert_walk_frames(session, peer, 49)
                at = state['world_seconds']
                if control == 'revoke':
                    session.set_walkway(False)
                else:
                    getattr(session, control)()
                self.assertEqual(peer.calls[49:], [('leave', {'id': visit})])
                self.assert_unearned(state)
                if control != 'revoke':
                    session.tick(1)
                    self.assertEqual(state['world_seconds'], at)
                    self.assertEqual(len(peer.calls), 50)
                if control == 'pause':
                    session.resume()
                if control != 'stop':
                    self.assert_home_continues(session, state, mind, peer)

    def test_peer_loss_before_leave_and_broken_pipe_continue_at_home(self):
        for loss in ('disconnect', 'liveness', 'broken pipe'):
            with self.subTest(loss=loss):
                session, state, mind, peer = fixture()
                visit = self.assert_walk_frames(session, peer, 49)
                expected = []
                if loss == 'disconnect':
                    session.disconnect()
                elif loss == 'liveness':
                    peer.alive = False
                else:
                    def broken(receipt):
                        raise BrokenPipeError('fixture transport lost before leave')
                    peer.reply = broken
                    expected = [('leave', {'id': visit})]
                session.tick(DT)
                self.assertEqual(peer.calls[49:], expected)
                self.assert_home_continues(session, state, mind, peer)
