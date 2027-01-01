# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#178: keep earned scoring inputs across a LiveWorld restart, not desktop access."""
import asyncio
from copy import deepcopy
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules.inner_world import experience, store
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from prototypes.kde import presence, test_live_visit as seat_fixture, test_rest as motion_fixture

REST, WALK, STRETCH = motion_fixture.REST, motion_fixture.WALK, motion_fixture.STRETCH
SEAT = seat_fixture.SEAT
OBJECTS = {REST: 'rest_space', WALK: 'walkway', STRETCH: 'stretch_space', SEAT: 'support'}
LEARNING = ('last_done', 'tries', 'familiar')


class BodyLearningTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'HOME': root, 'SARAH_STATE_DIR': root}))
        self.now = 0

    def world(self, character):
        outcomes = []
        home = load_home()
        if character == SEAT:
            # Keep the serial seat fixture's two real home competitors.
            home['actions'] = {key: home['actions'][key] for key in ('nap', 'make_tea')}
        world = LiveWorld(character, home, clock=lambda: self.now,
                          on_outcome=lambda action, result: outcomes.append(
                              (action['id'], result['succeeded'])))
        return world, outcomes

    def attach(self, world, mind, action, peer=None):
        if action == SEAT:
            peer = seat_fixture.Body()
            session = presence.ActivitySession(world.life, mind, peer)
        else:
            peer = peer if peer is not None else motion_fixture.Peer()
            session = presence.PacedMotionSession(
                world.life, mind, peer, cancel=peer.cancel, sleep=peer.dwell,
                pause_sleep=peer.pause, clock=world.clock, receipt_timeout=motion_fixture.WAIT)
        world.attach_session(session)
        self.addAsyncCleanup(self.close, world, session)
        return session, peer

    @staticmethod
    async def close(world, session):
        world.detach_session()
        if isinstance(session, presence.PacedMotionSession):
            await asyncio.wait_for(session.aclose(), motion_fixture.WAIT)

    def advance(self, world, mind, ticks):
        for _ in range(ticks):
            self.now += 1
            world.tick(mind)
            self.assertFalse(world.broken)

    @staticmethod
    def offer(session, action):
        if action == SEAT:
            session.update(seat_fixture.FRAME)
        else:
            offers = {REST: session.set_rest, WALK: session.set_walkway, STRETCH: session.set_stretch}
            offers[action](True)

    def start(self, action, peer=None):
        self.now = 0
        world, outcomes = self.world(action)
        mind = presence.fixture_mind(0)
        mind.needs.from_dict(dict.fromkeys(mind.needs.to_dict(), 0.0))
        if action == SEAT:
            mind.needs.from_dict(dict(fatigue=.15, boredom=.4))
            mind.drives.from_dict(dict(rest=.6, social=0, explore=0, focus=0))
            mind.mbti.from_dict(dict(energy=80))
        else:
            keys = ('fatigue', 'boredom', 'exhaustion', 'thirst')
            mind.needs.from_dict(dict(zip(keys, motion_fixture.NEEDS[action])))
        session, peer = self.attach(world, mind, action, peer)
        for offer in (SEAT,) if action == SEAT else (WALK, STRETCH, REST):
            self.offer(session, offer)
        world.tick(mind)  # Seed the real LiveWorld clock.
        self.assertEqual(peer.calls, [])
        self.advance(world, mind, 1)
        self.assertEqual(world.life.state['activity']['action'], action)
        return world, mind, session, peer, outcomes

    async def finish(self, action):
        world, mind, session, peer, outcomes = self.start(action)
        if action == SEAT:
            self.assertTrue(session.contact)
        else:
            await motion_fixture.reached(peer.departed)
            self.assertEqual(peer.painted, list(range(49)))
        seconds = world.life.home['actions'][action]['seconds']
        self.advance(world, mind, seconds)
        self.assertEqual(outcomes, [(action, True)])
        self.assertIsNone(world.life.state['activity'])
        self.assertFalse(session.contact)
        world.save()
        return world, mind, session

    @staticmethod
    def learning(world, action):
        return deepcopy(tuple(world.life.state[key].get(action) for key in LEARNING))

    @staticmethod
    def rank(world, mind, action):
        return next(row for row in world.life.rank(mind) if row['id'] == action)

    @staticmethod
    def effects(world, mind):
        state = world.life.state
        return deepcopy((state['world_seconds'], state['history'], state['activity'], state['plan'],
                         state['decision'], mind.needs.to_dict(), mind.drives.to_dict(), mind.moved))

    def assert_no_grant(self, world, *, session=None):
        state = world.life.state
        self.assertFalse(set(OBJECTS).intersection(state['plan']))
        self.assertIsNone(state['activity'])
        self.assertNotIn((state['decision'] or {}).get('action'), OBJECTS)
        actions = world.life.home['actions']
        self.assertFalse({REST, WALK, STRETCH}.intersection(actions))
        if session is None:
            self.assertNotIn(SEAT, actions)
            self.assertFalse(set(OBJECTS.values()).intersection(state['objects']))
        else:
            for key in OBJECTS.values():
                support = state['objects'].get(key, {})
                self.assertFalse(any(support.get(k) for k in ('available', 'confirmed', 'contact')))
            self.assertFalse(session.contact)
            self.assertIsNone(session.target)

    async def test_completed_visits_keep_exact_score_after_restart_and_a_fresh_offer(self):
        for action in (REST, WALK, STRETCH, SEAT):
            with self.subTest(action=action):
                original, mind, session = await self.finish(action)
                expected_rank = self.rank(original, mind, action)
                state = original.life.state
                at = state['world_seconds']
                expected_learning = (at, [True], {'level': .25, 'at': at})
                self.assertEqual(self.learning(original, action), expected_learning)
                self.assertIsNone(expected_rank['blocked'])
                self.assertIsNone(expected_rank['curious'])
                self.assertEqual(expected_rank['recent'], .6)
                self.assertEqual(expected_rank['expected'], 2 / 3)
                saved = store.saved(action)
                self.assertEqual([(r['action'], r['succeeded']) for r in saved['history']], [(action, True)])
                self.assertFalse(set(OBJECTS.values()).intersection(saved['objects']))
                self.assertIsNone(saved['activity'])
                await self.close(original, session)

                restarted, outcomes = self.world(action)
                self.assert_no_grant(restarted)
                self.assertEqual(restarted.life.state['history'], saved['history'])
                self.assertEqual(restarted.life.state['world_seconds'], at)
                self.assertEqual(self.learning(restarted, action), (None, None, None))
                before = self.effects(restarted, mind)
                for _ in range(2):  # Repeat on the same life without advancing its clock.
                    session, peer = self.attach(restarted, mind, action)
                    self.assert_no_grant(restarted, session=session)
                    if action == SEAT:
                        self.assertIsNotNone(self.rank(restarted, mind, action)['blocked'])
                    self.offer(session, action)
                    self.assertEqual(self.effects(restarted, mind), before)
                    self.assertEqual(peer.calls, [])
                    self.assertEqual(outcomes, [])
                    actual_rank = self.rank(restarted, mind, action)
                    self.assertEqual((actual_rank, self.learning(restarted, action)),
                                     (expected_rank, expected_learning))
                    await self.close(restarted, session)
                    self.assert_no_grant(restarted)

    async def test_cancelled_rest_does_not_learn_when_offered_again(self):
        peer = motion_fixture.Peer(gates=True)
        original, mind, session, _, outcomes = self.start(REST, peer)
        before = self.effects(original, mind)
        await motion_fixture.reached(peer.at_midpoint)
        session.revoke()
        self.assertEqual(peer.cancelled, [peer.calls[0][1]['id']])
        self.assertFalse(peer.visible)
        self.assertEqual(self.effects(original, mind)[-3:], before[-3:])
        self.assertEqual(outcomes, [])
        self.assertEqual(self.learning(original, REST), (None, None, None))
        original.save()
        await self.close(original, session)

        restarted, outcomes = self.world(REST)
        self.assertEqual(restarted.life.state['history'], [])
        self.assert_no_grant(restarted)
        before = self.effects(restarted, mind)
        session, fresh_peer = self.attach(restarted, mind, REST)
        self.assert_no_grant(restarted, session=session)
        self.offer(session, REST)
        rank = self.rank(restarted, mind, REST)
        self.assertEqual((rank['recent'], rank['expected'], rank['curious']),
                         (0, .5, 'it is new to her'))
        self.assertEqual(self.learning(restarted, REST), (None, None, None))
        self.assertEqual(self.effects(restarted, mind), before)
        self.assertEqual((fresh_peer.calls, outcomes), ([], []))

    async def test_only_matching_ordered_successes_supply_missing_learning(self):
        original, mind, session = await self.finish(REST)
        await self.close(original, session)
        saved = store.saved(REST)
        valid = dict(saved['history'][0], at=2)
        expected = experience.chance([False])
        surprised = dict(valid, at=4, expected=expected, surprise=1 - expected,
                         noticed=f"{valid['noticed']} That surprised her: she had given it {expected:.0%}.")
        saved['history'] = [valid, dict(valid), surprised, dict(valid, at=3),
                            dict(valid, at=saved['world_seconds'] + 1),
                            dict(valid, at=5, label='Not the bundled label'),
                            dict(valid, at=6, noticed=valid['noticed'] + ' Extra text.'),
                            dict(valid, at=7, succeeded=False), dict(valid, at=8, action='pasted_visit'),
                            dict(valid, at=9, noticed=surprised['noticed'] + ' Extra text.'),
                            dict(valid, at=10, succeeded=1)]
        store.save_state(REST, saved)
        restarted, outcomes = self.world(REST)
        state = restarted.life.state
        # Only the cleaned rows normally arrive from disk. Exercise the same session boundary
        # with malformed in-memory entries too, without teaching the store about desktop IDs.
        state['history'].extend([None, dict(valid, at=True), dict(valid, at=float('nan')),
                                 dict(valid, at=11, action=[]), dict(valid, at=12, noticed=None)])
        state['last_done']['nap'] = 1
        state['tries']['nap'] = [False]
        state['familiar']['nap'] = {'level': .25, 'at': 1}
        state['familiar'][REST] = {'level': .9, 'at': 1}  # Existing input must win.
        before = self.effects(restarted, mind)
        session, peer = self.attach(restarted, mind, REST)
        self.assert_no_grant(restarted, session=session)
        self.assertEqual(tuple(state[key] for key in LEARNING), (
            {'nap': 1, REST: 4}, {'nap': [False], REST: [True, True]},
            {'nap': {'level': .25, 'at': 1}, REST: {'level': .9, 'at': 1}}))
        self.assertEqual(self.effects(restarted, mind), before)
        self.assertEqual((peer.calls, outcomes), ([], []))
