# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#175: 1 Hz LiveWorld, full home, disposable saves, event-gated render receipts."""
import asyncio
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules import operator_stop
from modules.inner_world import store
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from prototypes.kde import presence

WALK, STRETCH, TEA = 'desktop_walk', 'desktop_stretch', 'make_tea'
BODY_ACTIONS = {WALK, STRETCH, 'window_seat'}
BODY_OBJECTS = {'walkway', 'stretch_space', 'support'}
NEEDS = {WALK: (.05, .95, 0), STRETCH: (.85, .20, 0), TEA: (.05, .20, 1)}
WAIT = 5


class RenderPeer:
    def __init__(self, *, hold=None, forge=None, reply_after_timeout=False):
        self.hold, self.forge, self.reply_after_timeout = hold, forge, reply_after_timeout
        self.entered, self.release = asyncio.Event(), asyncio.Event()
        self.departed, self.hidden = asyncio.Event(), asyncio.Event()
        self.calls, self.sleeps, self.cancelled, self.painted = [], [], [], []
        self.in_flight = self.peak = self.late = 0
        self.visible = False

    @staticmethod
    def receipt(op, payload):
        reply = dict(op=op, status='completed', **payload)
        if op == 'walk':
            reply.update(grounded=True, distance=payload['step'] / 20)
        elif op == 'stretch':
            reply.update(grounded=True, handHeight=.25 if payload['step'] == 24 else -.55)
        return reply

    def render(self, op, payload):
        self.visible = op != 'leave'
        if self.visible:
            self.painted.append(payload['step'])
        else:
            self.departed.set()
        reply = self.receipt(op, payload)
        if payload.get('step', op) == self.forge:
            reply['id'] -= 1
        return reply

    def sync_send(self, op, payload):
        self.calls.append((op, payload))
        return self.render(op, payload)

    async def send(self, op, payload):
        self.calls.append((op, payload))
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            if payload.get('step', op) == self.hold:
                self.entered.set()
                try:
                    await self.release.wait()
                except asyncio.CancelledError:
                    if not self.reply_after_timeout:
                        raise
                    self.late += 1
                    return self.receipt(op, payload)  # Late matching reply, not a new paint.
            return self.render(op, payload)
        finally:
            self.in_flight -= 1

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        await asyncio.sleep(0)

    def cancel(self, visit):
        self.cancelled.append(visit)
        self.visible = False
        self.hidden.set()


class CadenceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.character = 'sarah'
        self.case = 0

    def open_world(self, choice, body, *, synchronous=False, receipt_timeout=1, clock=None):
        self.case += 1
        self.enterContext(patch.dict(os.environ, {'HOME': str(self.root),
                                                 'SARAH_STATE_DIR': str(self.root / str(self.case))}))
        self.now = 0
        self.body, self.outcomes = body, []
        self.world = LiveWorld(self.character, load_home(), clock=lambda: self.now,
                               on_outcome=lambda action, result: self.outcomes.append(
                                   (action['id'], result['succeeded'])))
        self.state = self.world.life.state
        fatigue, boredom, thirst = NEEDS[choice]
        self.mind = presence.fixture_mind(thirst)
        self.mind.needs.from_dict(dict.fromkeys(self.mind.needs.to_dict(), 0.0))
        self.mind.needs.from_dict(dict(fatigue=fatigue, boredom=boredom, thirst=thirst))
        # Same scenario on the base: the real serial adapter still sends, but too slowly.
        adapter = getattr(presence, 'PacedMotionSession', None)
        self.paced = adapter is not None and not synchronous
        if self.paced:
            self.session = adapter(self.world.life, self.mind, body.send, cancel=body.cancel,
                                   sleep=body.sleep, clock=clock or self.world.clock,
                                   receipt_timeout=receipt_timeout)
        else:
            self.session = presence.ActivitySession(self.world.life, self.mind, body.sync_send)
        self.world.attach_session(self.session)
        self.addAsyncCleanup(self.close_world, self.world, self.session)
        self.session.set_walkway(True)
        self.session.set_stretch(True)
        self.assertEqual(body.calls, [], 'offering space does not request appearance')
        self.world.tick(self.mind)  # Seed the life clock at zero.
        self.advance()
        self.assertEqual(self.state['decision']['action'], choice)

    async def close_world(self, world, session):
        world.detach_session()
        close = getattr(session, 'aclose', None)
        if close is not None:
            await asyncio.wait_for(close(), WAIT)

    def advance(self, ticks=1):
        for _ in range(ticks):
            self.now += 1
            self.world.tick(self.mind)
            self.assertFalse(self.world.broken)

    def assert_unearned(self):
        self.assertFalse(BODY_ACTIONS.intersection(self.state['last_done']))
        self.assertFalse(BODY_ACTIONS.intersection(self.state['tries']))
        self.assertFalse(any(row['action'] in BODY_ACTIONS for row in self.state['history']))
        self.assertFalse(any(action in BODY_ACTIONS for action, _ in self.outcomes))

    def projected_save(self):
        saved = store.saved(self.character)
        self.assertFalse(BODY_OBJECTS.intersection(saved['objects']))
        self.assertFalse(BODY_ACTIONS.intersection(saved['plan']))
        self.assertNotIn((saved['activity'] or {}).get('action'), BODY_ACTIONS)
        decision = saved['decision'] or {}
        self.assertNotIn(decision.get('action'), BODY_ACTIONS)
        self.assertFalse(any(row['id'] in BODY_ACTIONS for row in decision.get('ranked', [])))
        self.assertFalse(any(BODY_ACTIONS.intersection(row['steps']) for row in decision.get('plans', [])))
        return saved

    async def test_walk_and_stretch_complete_by_the_next_tick_after_leave(self):
        for op, action in (('walk', WALK), ('stretch', STRETCH)):
            with self.subTest(op=op):
                body = RenderPeer(hold='leave')
                self.open_world(action, body)
                started = self.now
                visit = await self.reach_departure(body) if self.paced else body.calls[0][1]['id']
                if self.paced:
                    self.assertEqual(body.sleeps, [1 / 12] * 49)
                    self.assertAlmostEqual(sum(body.sleeps), 49 / 12)
                    self.assertTrue(body.visible)
                    self.advance(4)  # Even with frame 48 painted, leave is still outstanding.
                    self.assert_unearned()
                    body.release.set()
                    await asyncio.wait_for(body.departed.wait(), WAIT)
                    self.assert_unearned()  # Transport completion is not a life tick.
                    self.advance()
                else:
                    self.advance(5)
                expected = [(op, {'id': visit, 'step': step}) for step in range(49)]
                self.assertEqual(len(body.calls), 50, f'only {len(body.calls)} sends after {self.now - started}s')
                self.assertEqual(body.calls, [*expected, ('leave', {'id': visit})])
                self.assertEqual(body.painted, list(range(49)))
                self.assertFalse(body.visible)
                self.assertEqual(body.cancelled, [])
                self.assertEqual(self.outcomes, [(action, True)])
                self.assertEqual(self.now - started, 5)
                self.advance()
                self.assertEqual(self.outcomes, [(action, True)])
                self.assertEqual(len(body.calls), 50)
                self.assert_restart_has_only_history(action)

    async def reach_departure(self, body):
        before = deepcopy(self.state), self.mind.needs.to_dict()
        await asyncio.wait_for(body.entered.wait(), WAIT)
        self.assertEqual((self.state, self.mind.needs.to_dict()), before)
        self.assert_unearned()
        self.projected_save()  # Active visit, before the host even replies to leave.
        self.assertNotIn('support', self.state['objects'])
        self.assertNotIn('window_seat', self.world.life.home['actions'])
        self.assertEqual(body.peak, 1)
        self.assertEqual(body.calls[-1][0], 'leave')
        return body.calls[-1][1]['id']

    def assert_restart_has_only_history(self, action):
        saved = self.projected_save()
        self.assertEqual([(row['action'], row['succeeded']) for row in saved['history']], [(action, True)])
        restarted = LiveWorld(self.character, load_home(), clock=self.world.clock)
        self.assertEqual(restarted.life.state['history'], saved['history'])
        self.assertFalse(BODY_OBJECTS.intersection(restarted.life.state['objects']))
        self.assertFalse(BODY_ACTIONS.intersection(restarted.life.home['actions']))
        peer = RenderPeer()
        session = presence.PacedMotionSession(restarted.life, self.mind, peer.send, cancel=peer.cancel)
        restarted.attach_session(session)
        self.addAsyncCleanup(self.close_world, restarted, session)
        for name in ('walkway', 'stretch_space'):
            self.assertFalse(restarted.life.state['objects'][name]['available'])
        self.assertEqual(peer.calls, [])

    async def test_serial_control_still_takes_49_daemon_ticks_to_leave(self):
        body = RenderPeer()
        self.open_world(WALK, body, synchronous=True)
        self.advance(48)
        self.assertEqual(body.painted, list(range(49)))
        self.assert_unearned()
        self.assertTrue(body.visible)
        self.advance()
        self.assertEqual(self.now - 1, 49)
        self.assertEqual(self.outcomes, [(WALK, True)])
        self.assertFalse(body.visible)

    async def test_a_blocked_frame_does_not_block_world_or_heartbeat(self):
        body = RenderPeer(hold=0)
        self.open_world(WALK, body)
        await asyncio.wait_for(body.entered.wait(), WAIT)
        heartbeat = asyncio.Event()

        def beat():
            self.advance()
            heartbeat.set()

        asyncio.get_running_loop().call_soon(beat)
        await asyncio.wait_for(heartbeat.wait(), WAIT)
        self.assertEqual(self.state['activity']['progress'], 1)
        self.assertEqual(body.in_flight, 1)
        self.assertEqual(body.peak, 1)
        self.assertEqual(len(body.calls), 1)
        self.assertEqual(body.sleeps, [])
        self.assert_unearned()
        await self.close_world(self.world, self.session)
        self.assertEqual(body.cancelled, [body.calls[0][1]['id']])
        self.assertEqual(body.in_flight, 0)

    async def test_fast_receipts_do_not_replace_four_elapsed_seconds(self):
        at = 0
        body = RenderPeer()
        self.open_world(WALK, body, clock=lambda: at)
        await asyncio.wait_for(body.departed.wait(), WAIT)
        self.advance(4)  # Five life ticks so far, but the transport's clock hasn't moved.
        self.assertEqual(len(body.calls), 50)
        self.assert_unearned()
        at = 4
        self.advance()
        self.assertEqual(self.outcomes, [(WALK, True)])

    async def test_dropped_late_or_forged_replies_hide_without_credit(self):
        for fault, hold, forge, late, sends in (
                ('dropped sample', 2, None, False, 3),
                ('late leave', 'leave', None, True, 50),
                ('forged sample', None, 2, False, 3),
                ('forged leave', None, 'leave', False, 50)):
            with self.subTest(fault=fault):
                body = RenderPeer(hold=hold, forge=forge, reply_after_timeout=late)
                self.open_world(WALK, body, receipt_timeout=.1)
                await asyncio.wait_for(body.hidden.wait(), WAIT)
                self.assertEqual(body.cancelled, [body.calls[0][1]['id']])
                self.assertEqual(body.late, int(late))
                self.assertFalse(body.visible)
                self.assertEqual(body.in_flight, 0)
                self.assertEqual(len(body.calls), sends)
                self.advance(6)
                self.assertEqual(len(body.calls), sends)
                self.assert_unearned()
                self.assertFalse(self.state['objects']['walkway']['available'])

    async def test_controls_invalidate_a_visit_with_leave_in_flight(self):
        for control in ('withdraw', 'revoke', 'stop', 'pause', 'detach', 'request', 'loss'):
            with self.subTest(control=control):
                body = RenderPeer(hold='leave')
                self.open_world(WALK, body)
                visit = await self.reach_departure(body)
                self.advance(4)
                try:
                    self.interrupt(control)
                    self.assertEqual(body.cancelled, [visit])
                    self.assertFalse(body.visible)
                    body.release.set()
                    self.advance()
                    await self.close_world(self.world, self.session)
                    self.assertEqual(body.in_flight, 0)
                    self.assertEqual(body.cancelled, [visit])
                    self.assertFalse(body.departed.is_set())
                    self.assert_unearned()
                finally:
                    if control == 'stop':
                        operator_stop.resume()

    def interrupt(self, control):
        if control == 'withdraw':
            self.session.set_walkway(False)
        elif control == 'revoke':
            self.session.revoke()
        elif control == 'stop':
            operator_stop.stop('isolated cadence test')
            self.advance()
        elif control == 'pause':
            store.set_paused(self.character, True)
            self.advance()
        elif control == 'detach':
            self.world.detach_session()
        elif control == 'request':
            store.ask(self.character, TEA)
            self.advance()
            self.assertEqual(self.state['activity']['action'], TEA)
        else:
            self.session.disconnect()  # The real host reports pipe loss through this door.

    async def test_revocation_after_leave_but_before_the_next_tick(self):
        body = RenderPeer(hold='leave')
        self.open_world(WALK, body)
        visit = await self.reach_departure(body)
        self.advance(4)
        body.release.set()
        await asyncio.wait_for(body.departed.wait(), WAIT)
        self.assert_unearned()
        self.session.revoke()
        self.advance(6)
        self.assertEqual(len(body.calls), 50)
        self.assertEqual(body.cancelled, [visit])
        self.assert_unearned()

    async def test_high_thirst_makes_tea_without_a_single_send(self):
        body = RenderPeer()
        self.open_world(TEA, body)
        for _ in range(360):
            if self.outcomes:
                break
            self.advance()
        await asyncio.sleep(0)
        self.assertEqual(self.outcomes, [(TEA, True)])
        self.assertEqual(self.state['objects']['kettle']['cups'], 1)
        self.assertEqual(body.calls, [])
        self.assertEqual(body.cancelled, [])
        self.projected_save()
