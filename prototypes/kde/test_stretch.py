# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#175: real ranking, body clock and disposable saves; the peer supplies receipts."""
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules.inner_world import store
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.soul.mental_state.mental_state import MentalState
from prototypes.kde import presence

DT = 1 / 12
WALK, STRETCH, TEA = 'desktop_walk', 'desktop_stretch', 'make_tea'
BODY_ACTIONS = {WALK, STRETCH, 'window_seat'}
BODY_OBJECTS = {'walkway', 'stretch_space', 'support'}
TRAITS = dict(energy=80, mind=85, nature=15, tactics=25, identity=95)
CASES = {
    WALK: dict(fatigue=.05, boredom=.95, thirst=0),
    STRETCH: dict(fatigue=.85, boredom=.20, thirst=0),
    TEA: dict(fatigue=.05, boredom=.20, thirst=1),
}


def mind_for(choice):
    mind = MentalState()
    mind.mbti.from_dict(TRAITS)
    mind.needs.from_dict(dict.fromkeys(mind.needs.to_dict(), 0.0))
    mind.needs.from_dict(CASES[choice])
    mind.drives.from_dict(dict(rest=.6, explore=0, social=0, focus=0))
    return mind


def fixture_home():
    home = load_home()
    # Keep ordinary fatigue and thirst competitors, with their real data and cells.
    home['actions'] = {key: home['actions'][key] for key in ('nap', TEA)}
    return home


class Peer:
    def __init__(self):
        self.calls = []
        self.alive = True
        self.reply = lambda receipt: receipt

    def there(self):
        return self.alive

    def __call__(self, op, payload):
        self.calls.append((op, payload))
        receipt = dict(op=op, id=payload['id'], status='completed')
        if op == 'stretch':
            step = payload['step']
            receipt.update(step=step, grounded=True, handHeight=.25 if step == 24 else -.55)
        elif op == 'walk':
            step = payload['step']
            receipt.update(step=step, grounded=True, distance=step / 20)
        return self.reply(receipt)


def offer_stretch(session, available):
    # Leave baseline execution intact so it fails on missing behaviour, not import.
    offer = getattr(session, 'set_stretch', None)
    if offer is not None:
        offer(available)


class StretchTest(unittest.TestCase):
    def fixture(self, choice=STRETCH, *, walk=False, stretch=True):
        home, peer, mind = fixture_home(), Peer(), mind_for(choice)
        state = store.initial_state(home)
        session = presence.ActivitySession(InnerLife(home, state), mind, peer)
        if walk:
            session.set_walkway(True)
        if stretch:
            offer_stretch(session, True)
        self.assertEqual(peer.calls, [])
        self.assertIsNone(state['activity'])
        self.assertIsNone(state['decision'])
        return session, state, mind, peer

    def assert_unearned(self, state):
        self.assertNotIn(STRETCH, state['last_done'])
        self.assertNotIn(STRETCH, state['tries'])
        self.assertFalse(any(row['action'] == STRETCH for row in state['history']))

    def samples(self, session, peer, count):
        for i in range(count):
            session.tick(DT)
            self.assertEqual(len(peer.calls), i + 1)
            if i == 0:
                visit = peer.calls[0][1]['id']
                self.assertIs(type(visit), int)
                self.assertGreater(visit, 0)
            self.assertEqual(peer.calls[-1], ('stretch', {'id': visit, 'step': i}))
        return visit

    def test_identical_offers_distinct_needs(self):
        for expected in CASES:
            with self.subTest(expected=expected):
                session, state, _, peer = self.fixture(expected, walk=True)
                here = state['position'][:]
                session.tick(DT)
                self.assertEqual(state['decision']['action'], expected)
                self.assertEqual(state['activity']['action'], expected)
                contenders = {row['id']: row for row in state['decision']['ranked']}
                for action in (WALK, STRETCH):
                    self.assertIsNone(contenders[action]['blocked'])
                    self.assertEqual(session.life.home['actions'][action]['cell'], tuple(here))
                self.assertEqual([op for op, _ in peer.calls], {
                    WALK: ['walk'], STRETCH: ['stretch'], TEA: [],
                }[expected])
                self.assertEqual(state['position'], here)

    def test_stretch_is_optional_and_cannot_interrupt_home(self):
        session, state, mind, peer = self.fixture(TEA, stretch=False)
        self.assertFalse(state['objects'].get('stretch_space', {}).get('available'))
        session.tick(DT)
        tea = state['activity']
        self.assertEqual(tea['action'], TEA)
        mind.needs.from_dict(CASES[STRETCH])
        session.set_walkway(True)
        offer_stretch(session, True)
        for _ in range(36):
            session.tick(1)
        self.assertIs(state['activity'], tea)
        self.assertGreater(tea['progress'], 0)
        self.assertEqual(peer.calls, [])
        self.assert_unearned(state)

    def test_stretch_offer_cannot_start_during_a_walk(self):
        session, state, mind, peer = self.fixture(WALK, walk=True, stretch=False)
        session.tick(DT)
        walk = state['activity']
        self.assertEqual(walk['action'], WALK)
        visit = peer.calls[0][1]['id']
        mind.needs.from_dict(CASES[STRETCH])
        offer_stretch(session, True)
        session.tick(DT)
        offer_stretch(session, False)
        session.tick(DT)
        self.assertIs(state['activity'], walk)
        self.assertEqual(peer.calls, [('walk', {'id': visit, 'step': i}) for i in range(3)])
        self.assertTrue(state['objects']['walkway']['available'])
        self.assert_unearned(state)

    def test_full_visit_one_frame_per_tick_credit_only_after_leave(self):
        session, state, mind, peer = self.fixture(walk=True)
        needs, here = mind.needs.to_dict(), state['position'][:]
        visit = self.samples(session, peer, 1)
        session.set_walkway(False)  # The unrelated offer cannot release a stretch.
        session.tick(DT / 2)
        self.assertEqual(len(peer.calls), 1)
        session.tick(DT / 2)
        self.assertEqual(peer.calls[-1], ('stretch', {'id': visit, 'step': 1}))
        for step in range(2, 49):
            session.tick(1)  # Even a late caller paints at most one sample.
            self.assertEqual(len(peer.calls), step + 1)
            self.assertEqual(peer.calls[-1], ('stretch', {'id': visit, 'step': step}))
        self.assertAlmostEqual(state['activity']['progress'], 47 * DT)
        self.assertAlmostEqual(state['world_seconds'], 4)
        self.assert_unearned(state)
        self.assertEqual(mind.needs.to_dict(), needs)
        at_leave = []

        def observe_leave(receipt):
            at_leave.append((list(state['history']), mind.needs.to_dict()))
            return receipt

        peer.reply = observe_leave
        session.tick(DT)
        self.assertEqual(at_leave, [([], needs)])
        self.assertEqual(peer.calls[49:], [('leave', {'id': visit})])
        self.assertEqual([(row['action'], row['succeeded']) for row in state['history']], [(STRETCH, True)])
        self.assertEqual(state['tries'][STRETCH], [True])
        self.assertAlmostEqual(state['last_done'][STRETCH] - DT, 4)
        self.assertAlmostEqual(mind.needs.fatigue, .43)
        self.assertAlmostEqual(mind.needs.boredom, .05)
        self.assertEqual(state['position'], here)
        self.assertFalse(state['objects']['stretch_space']['confirmed'])
        self.assertFalse(session.contact)

    def test_bad_samples_and_leave_cannot_earn_credit(self):
        cases = (
            (0, {'handHeight': -.30}), (0, {'op': 'walk'}), (1, {'id': True}),
            (7, {'handHeight': -1.51}), (7, {'handHeight': 1.01}),
            (7, {'handHeight': float('inf')}), (7, {'handHeight': float('nan')}),
            (7, {'handHeight': False}), (7, {'grounded': 1}), (7, {'step': 7.0}),
            (24, {'handHeight': .10}), (24, {'handHeight': -.55}),
            (24, {'status': 'unsupported'}), (24, None), (24, {'handHeight': None}),
            (48, {'handHeight': .25}), (48, {'handHeight': -.30}),
            (49, {'frame': None}), (49, {'id': -1}), (49, None),
        )
        for step, forged in cases:
            with self.subTest(step=step, forged=forged):
                session, state, mind, peer = self.fixture()
                needs = mind.needs.to_dict()
                if step:
                    self.samples(session, peer, step)

                def reply(receipt):
                    if receipt['op'] == 'leave' and step != 49:
                        return receipt
                    return None if forged is None else receipt | forged

                peer.reply = reply
                session.tick(DT)
                self.assertEqual(len(peer.calls), min(step + 2, 50))
                self.assertEqual(peer.calls[-1], ('leave', {'id': peer.calls[0][1]['id']}))
                self.assertFalse(state['objects']['stretch_space']['available'])
                self.assertNotEqual((state['activity'] or {}).get('action'), STRETCH)
                self.assertEqual(mind.needs.to_dict(), needs)
                self.assert_unearned(state)

    def test_interruptions_at_final_frame_revoke_without_credit(self):
        for control in ('pause', 'revoke', 'stop', 'disconnect', 'peer_loss', 'lost_in_leave'):
            with self.subTest(control=control):
                session, state, mind, peer = self.fixture(walk=True)
                needs = mind.needs.to_dict()
                visit = self.samples(session, peer, 49)
                if control == 'peer_loss':
                    peer.alive = False
                elif control == 'lost_in_leave':
                    def reply(receipt):
                        peer.alive = False
                        return receipt

                    peer.reply = reply
                else:
                    getattr(session, control)()
                session.tick(DT)
                expected = [] if control in ('disconnect', 'peer_loss') else [('leave', {'id': visit})]
                self.assertEqual(peer.calls[49:], expected)
                for key in ('stretch_space', 'walkway'):
                    self.assertFalse(state['objects'].get(key, {}).get('available'))
                self.assertNotIn(STRETCH, session.life.home['actions'])
                self.assertNotIn(WALK, session.life.home['actions'])
                self.assertEqual(mind.needs.to_dict(), needs)
                self.assert_unearned(state)
                if control == 'pause':
                    offer_stretch(session, True)
                    session.resume()
                    session.tick(DT)
                    self.assertEqual(peer.calls[49:], expected)

    def test_old_visit_cannot_answer_a_fresh_offer_after_pause(self):
        session, state, _, peer = self.fixture()
        previous = self.samples(session, peer, 1)
        session.pause()
        session.resume()
        offer_stretch(session, True)
        peer.reply = lambda receipt: receipt | {'id': previous} if receipt['op'] == 'stretch' else receipt
        session.tick(DT)
        op, payload = peer.calls[2]
        self.assertEqual((op, payload['step']), ('stretch', 0))
        self.assertGreater(payload['id'], previous)
        self.assertEqual(peer.calls[3:], [('leave', {'id': payload['id']})])
        self.assertFalse(state['objects']['stretch_space']['available'])
        self.assert_unearned(state)

    def test_live_save_restart_drops_grants_but_keeps_earned_history(self):
        for complete in (False, True):
            with self.subTest(complete=complete), TemporaryDirectory() as root, patch.dict(
                    os.environ, {'HOME': root, 'SARAH_STATE_DIR': root}):
                self.live_restart(complete)

    def live_restart(self, complete):
        frame, outcomes = 0, []
        world = LiveWorld('stretch-fixture', fixture_home(), clock=lambda: frame / 12,
                          on_outcome=lambda action, result: outcomes.append((action['id'], result['succeeded'])))
        peer, mind = Peer(), mind_for(STRETCH)
        session = presence.ActivitySession(world.life, mind, peer)
        world.attach_session(session)
        try:
            session.set_walkway(True)
            offer_stretch(session, True)
            for frame in range(50):
                world.tick(mind)
                if frame == 1:
                    self.assert_save_without_body()
            self.assertEqual(len(peer.calls), 49)
            self.assertEqual(peer.calls[-1][0], 'stretch')
            self.assert_unearned(world.life.state)
            self.assertEqual(outcomes, [])
            world.save()
            self.assertEqual(self.assert_save_without_body()['history'], [])
            if complete:
                frame += 1
                world.tick(mind)
                self.assertEqual(outcomes, [(STRETCH, True)])
                self.assertEqual(peer.calls[-1], ('leave', {'id': peer.calls[0][1]['id']}))
            saved = self.assert_save_without_body()
        finally:
            world.detach_session()
        self.assertFalse(BODY_OBJECTS.intersection(world.life.state['objects']))

        # Read the active projected save (or the post-leave automatic save),
        # not a second save after clean detach that could hide a leaked grant.
        reopened = LiveWorld('stretch-fixture', fixture_home(), clock=lambda: frame / 12)
        state = reopened.life.state
        self.assertFalse(BODY_OBJECTS.intersection(state['objects']))
        self.assertFalse(BODY_ACTIONS.intersection(reopened.life.home['actions']))
        self.assertEqual(state['history'], saved['history'])
        self.assertEqual(len(state['history']), int(complete))
        new_peer = Peer()
        new_session = presence.ActivitySession(reopened.life, mind, new_peer)
        reopened.attach_session(new_session)
        try:
            store.ask('stretch-fixture', TEA)
            start = frame
            for frame in range(start + 1, start + 37):
                reopened.tick(mind)
            self.assertEqual(state['activity']['action'], TEA)
            self.assertEqual(new_peer.calls, [])
            self.assertFalse(state['objects']['stretch_space']['available'])
            self.assert_save_without_body()
        finally:
            reopened.detach_session()

    def assert_save_without_body(self):
        raw = store.saved('stretch-fixture')
        self.assertFalse(BODY_OBJECTS.intersection(raw['objects']))
        self.assertFalse(BODY_ACTIONS.intersection(raw['plan']))
        self.assertNotIn((raw['activity'] or {}).get('action'), BODY_ACTIONS)
        decision = raw['decision'] or {}
        self.assertNotIn(decision.get('action'), BODY_ACTIONS)
        self.assertFalse(any(row['id'] in BODY_ACTIONS for row in decision.get('ranked', [])))
        self.assertFalse(any(BODY_ACTIONS.intersection(row['steps']) for row in decision.get('plans', [])))
        return raw
