# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#175: a 1 Hz disposable LiveWorld; no desktop, models, or real-time render sleeps."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules.inner_world import store
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from prototypes.kde import presence

WALK, STRETCH, REST, TEA = 'desktop_walk', 'desktop_stretch', 'desktop_rest', 'make_tea'
OFFERS = {WALK, STRETCH, REST}
OBJECTS = {'walkway', 'stretch_space', 'rest_space'}
NEEDS = {  # fatigue, boredom, exhaustion, thirst; other needs zero
    WALK: (.05, .75, 0, 0), STRETCH: (.98, 0, 0, 0),
    REST: (.62, .38, .90, 0), TEA: (.05, .20, 0, 1),
}
WAIT = 5


class Peer:
    """Already-painted receipts, with cancellable gates at paint, hold and leave."""

    def __init__(self, *, gates=False, fault=None):
        self.gates, self.fault = gates, fault
        self.at_midpoint, self.paint_midpoint = asyncio.Event(), asyncio.Event()
        self.holding, self.rise = asyncio.Event(), asyncio.Event()
        self.leaving, self.hide_layer = asyncio.Event(), asyncio.Event()
        self.first, self.departed, self.hidden = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.calls, self.painted, self.dwells, self.holds, self.cancelled = [], [], [], [], []
        self.visible = self.hold_cancelled = False
        self.alive, self.probes, self.in_flight, self.peak = True, 0, 0, 0

    @staticmethod
    def receipt(op, payload):
        row = dict(op=op, status='completed', **payload)
        step = payload.get('step')
        if op == 'rest':
            # Only the protocol landmarks are prescribed, not intermediate poses.
            row.update(grounded=True, headHeight={0: 1.59, 24: .03, 48: 1.59}.get(step, 1.0),
                       hipHeight=.03 if 12 <= step <= 36 else .90)
        elif op == 'walk':
            row.update(grounded=True, distance=step / 20)
        elif op == 'stretch':
            row.update(grounded=True, handHeight=.25 if step == 24 else -.55)
        return row

    async def __call__(self, op, payload):
        self.calls.append((op, payload))
        self.first.set()
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        step = payload.get('step')
        try:
            if op == 'leave':
                self.leaving.set()
                if self.gates:
                    await self.hide_layer.wait()
                self.visible = False
                self.departed.set()
            else:
                if step == 24:
                    self.at_midpoint.set()
                    if self.gates:
                        await self.paint_midpoint.wait()
                self.visible = True
                self.painted.append(step)
            receipt = self.receipt(op, payload)
            if self.fault is not None and self.fault[0] == payload.get('step', op):
                receipt.update(self.fault[1])
            return receipt
        finally:
            self.in_flight -= 1

    async def dwell(self, seconds):
        self.dwells.append(seconds)
        await asyncio.sleep(0)

    async def pause(self, seconds):
        self.holds.append(seconds)
        self.holding.set()
        if self.gates:
            try:
                await self.rise.wait()
            except asyncio.CancelledError:
                self.hold_cancelled = True
                raise

    def there(self):
        self.probes += 1
        return self.alive

    def cancel(self, visit):
        self.cancelled.append(visit)
        self.visible = False
        self.hidden.set()


async def reached(event):
    await asyncio.wait_for(event.wait(), WAIT)


class RestTest(unittest.IsolatedAsyncioTestCase):
    def open_world(self, choice, peer, *, motion_clock=None):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {'HOME': str(root), 'SARAH_STATE_DIR': str(root / 'state')}))
        self.now, self.outcomes = 0, []
        self.world = LiveWorld('sarah', load_home(), clock=lambda: self.now,
                               on_outcome=lambda action, result: self.outcomes.append(
                                   (action['id'], result['succeeded'])))
        self.state = self.world.life.state
        self.mind = presence.fixture_mind(0)
        self.mind.needs.from_dict(dict.fromkeys(self.mind.needs.to_dict(), 0.0))
        self.mind.needs.from_dict(dict(zip(('fatigue', 'boredom', 'exhaustion', 'thirst'), NEEDS[choice])))
        self.before = self.mind.needs.to_dict()
        # On the unchanged base, keep the old PacedMotionSession ranking walk / stretch / home.
        # The choice test must fail at the real decision, not at a missing import or keyword.
        adapter = presence.PacedMotionSession
        options = {'pause_sleep': peer.pause} if hasattr(adapter, 'set_rest') else {}
        self.session = adapter(self.world.life, self.mind, peer, cancel=peer.cancel, sleep=peer.dwell,
                               clock=motion_clock or self.world.clock, receipt_timeout=WAIT, **options)
        self.world.attach_session(self.session)
        self.addAsyncCleanup(self.close_world, self.world, self.session)
        self.assertNotIn('window_seat', self.world.life.home['actions'])
        self.assertNotIn('support', self.state['objects'])
        self.assertNotIn(REST, self.world.life.home['actions'])
        self.session.set_walkway(True)
        self.session.set_stretch(True)
        if options:
            self.session.set_rest(True)
        self.world.tick(self.mind)
        self.assertEqual(peer.calls, [])
        self.advance()
        self.assertEqual(self.state['decision']['action'], choice, self.state['decision']['reason'])
        return self.now

    @staticmethod
    async def close_world(world, session):
        world.detach_session()
        await asyncio.wait_for(session.aclose(), WAIT)

    def advance(self, ticks=1):
        for _ in range(ticks):
            self.now += 1
            self.world.tick(self.mind)
            self.assertFalse(self.world.broken)

    def assert_unearned(self):
        self.assertEqual(self.mind.needs.to_dict(), self.before)
        self.assertNotIn(REST, self.state['last_done'])
        self.assertNotIn(REST, self.state['tries'])
        self.assertFalse(any(row['action'] == REST for row in self.state['history']))
        self.assertEqual(self.outcomes, [])

    def saved_without_grants(self):
        self.world.save()
        saved = store.saved('sarah')
        self.assertFalse(OBJECTS.intersection(saved['objects']))
        self.assertFalse(OFFERS.intersection(saved['plan']))
        self.assertNotIn((saved['activity'] or {}).get('action'), OFFERS)
        decision = saved['decision'] or {}
        self.assertNotIn(decision.get('action'), OFFERS)
        self.assertFalse(any(row['id'] in OFFERS for row in decision.get('ranked', [])))
        self.assertFalse(any(OFFERS.intersection(row['steps']) for row in decision.get('plans', [])))
        return saved

    async def reach_hold(self, peer):
        await reached(peer.at_midpoint)
        self.assertEqual(peer.painted, list(range(24)))
        self.assertEqual(peer.holds, [], 'do not hold before the midpoint paint receipt')
        peer.paint_midpoint.set()
        await reached(peer.holding)
        visit = peer.calls[0][1]['id']
        self.assertEqual(peer.painted, list(range(25)))
        self.assertEqual(peer.calls, [('rest', {'id': visit, 'step': i}) for i in range(25)])
        self.assertEqual(peer.dwells, [1 / 12] * 25)
        self.assertEqual(peer.holds, [12])
        self.assertTrue(peer.visible)
        self.assertEqual(peer.in_flight, 0)
        return visit

    async def test_full_sequence_has_a_static_hold_and_only_one_outcome(self):
        peer = Peer(gates=True)
        started = self.open_world(REST, peer)
        self.advance(2)
        visit = await self.reach_hold(peer)
        self.saved_without_grants()  # Projection while a real visit is active.
        checks, progress = peer.probes, self.state['activity']['progress']
        for _ in range(12):
            self.advance()
            await asyncio.sleep(0)
            self.assertEqual(peer.painted, list(range(25)))
            self.assertEqual(len(peer.calls), 25)
        self.assertEqual(peer.probes - checks, 12)
        self.assertEqual(self.state['activity']['progress'] - progress, 12)
        self.assert_unearned()
        peer.rise.set()
        await reached(peer.leaving)
        self.advance(2)  # Both elapsed and frame 48 are insufficient without leave.
        self.assertEqual(self.now - started, 16)
        self.assertEqual(peer.painted, list(range(49)))
        self.assertEqual(peer.calls, [('rest', {'id': visit, 'step': i}) for i in range(49)]
                         + [('leave', {'id': visit})])
        self.assertEqual(peer.dwells, [1 / 12] * 49)
        self.assertEqual(peer.holds, [12])
        self.assertEqual(peer.peak, 1)
        self.assertTrue(peer.visible)
        self.assert_unearned()
        peer.hide_layer.set()
        await reached(peer.departed)
        self.assert_unearned()  # Only the next life tick may credit a painted visit.
        self.advance(2)
        self.assertEqual(self.outcomes, [(REST, True)])
        self.assertFalse(peer.visible)
        self.assertEqual(peer.cancelled, [])
        for need in ('fatigue', 'boredom', 'exhaustion'):
            self.assertLess(getattr(self.mind.needs, need), self.before[need])
        self.assertFalse(self.state['objects']['rest_space']['confirmed'])
        saved = self.saved_without_grants()
        restarted = LiveWorld('sarah', load_home())
        self.assertEqual(restarted.life.state['history'], saved['history'])
        self.assertEqual([(row['action'], row['succeeded']) for row in saved['history']], [(REST, True)])
        self.assertFalse(OBJECTS.intersection(restarted.life.state['objects']))
        self.assertFalse(OFFERS.intersection(restarted.life.home['actions']))

    async def test_fast_transport_and_life_ticks_cannot_replace_16_elapsed_seconds(self):
        elapsed = 0
        peer = Peer()
        self.open_world(REST, peer, motion_clock=lambda: elapsed)
        await reached(peer.departed)
        self.assertEqual(len(peer.calls), 50)
        elapsed = 15.999
        self.advance(16)
        self.assert_unearned()
        elapsed = 16
        self.advance()
        self.assertEqual(self.outcomes, [(REST, True)])

    async def test_interruptions_during_hold_and_after_confirmed_leave(self):
        for phase in ('hold', 'departed'):
            for control in ('withdraw', 'revoke', 'lost peer', 'request'):
                with self.subTest(phase=phase, control=control):
                    peer = Peer(gates=True)
                    self.open_world(REST, peer)
                    visit = await self.reach_hold(peer)
                    if phase == 'departed':
                        self.advance(16)
                        peer.rise.set()
                        peer.hide_layer.set()
                        await reached(peer.departed)
                    self.assert_unearned()
                    if control == 'withdraw':
                        self.session.set_rest(False)
                    elif control == 'revoke':
                        self.session.revoke()
                    elif control == 'lost peer':
                        peer.alive = False  # No disconnect callback: the next life tick must notice.
                        self.advance()
                    else:
                        store.ask('sarah', TEA)
                        self.advance()
                        self.assertEqual(self.state['activity']['action'], TEA)
                    self.assertEqual(peer.cancelled, [visit], 'hide/invalidate before returning')
                    self.assertFalse(peer.visible)
                    self.assertNotIn(REST, self.world.life.home['actions'])
                    self.assertEqual(self.state['objects']['rest_space'],
                                     {'available': False, 'confirmed': False})
                    self.saved_without_grants()
                    await self.close_world(self.world, self.session)
                    self.assertEqual(peer.hold_cancelled, phase == 'hold')
                    self.assertEqual(peer.in_flight, 0)
                    self.assertEqual(len(peer.calls), 25 if phase == 'hold' else 50)
                    self.assertEqual(peer.cancelled, [visit])
                    self.assert_unearned()

    async def test_invalid_sample_embedded_frame_and_leave_never_earn_credit(self):
        for fault, sends in (((24, {'headHeight': .04}), 25),
                             ((36, {'frame': 'host forgot to strip image'}), 37),
                             (('leave', {'status': 'ignored'}), 50)):
            with self.subTest(fault=fault):
                peer = Peer(fault=fault)
                self.open_world(REST, peer)
                await reached(peer.hidden)
                self.advance(20)
                self.assertEqual(len(peer.calls), sends)
                self.assertEqual(peer.cancelled, [peer.calls[0][1]['id']])
                self.assertFalse(peer.visible)
                self.assertNotIn(REST, self.world.life.home['actions'])
                self.saved_without_grants()
                self.assert_unearned()

    def test_receipt_protocol_and_joint_landmarks(self):
        verify = presence.confirmed_rest
        visit = 172
        for step in range(49):
            self.assertTrue(verify(Peer.receipt('rest', {'id': visit, 'step': step}), visit, step))
        midpoint = Peer.receipt('rest', {'id': visit, 'step': 24})
        self.assertTrue(verify(dict(midpoint, headHeight=.03 - 1e-6, hipHeight=.03 - 1e-6), visit, 24))
        self.assertTrue(verify(dict(midpoint, headHeight=.03 + 1e-6, hipHeight=.03 + 1e-6), visit, 24))
        for step, forged in (
                (0, {'headHeight': 1.58}), (48, {'hipHeight': .89}),
                (12, {'hipHeight': .031}), (36, {'hipHeight': .031}), (24, {'headHeight': .031}),
                (24, {'hipHeight': .029}), (1, {'headHeight': 2}), (47, {'hipHeight': .91}),
                (24, {'headHeight': float('nan')}), (24, {'hipHeight': float('inf')}),
                (24, {'headHeight': 10**1000}), (24, {'hipHeight': True}), (24, {'headHeight': '.03'}),
                (24, {'grounded': 1}), (24, {'id': 171}), (24, {'step': 24.0}),
                (24, {'op': 'stretch'}), (24, {'status': 'ignored'})):
            with self.subTest(step=step, fields=tuple(forged)):
                row = Peer.receipt('rest', {'id': visit, 'step': step})
                self.assertFalse(verify(dict(row, **forged), visit, step))
        for key in ('headHeight', 'hipHeight'):
            row = dict(midpoint)
            del row[key]
            self.assertFalse(verify(row, visit, 24))
        self.assertFalse(verify(dict(midpoint, step=-1), visit, -1))
        self.assertFalse(verify(dict(midpoint, step=49), visit, 49))
        self.assertFalse(verify(None, visit, 24))

    async def test_all_offers_compete_with_home_in_sarahs_existing_planner(self):
        for choice in (REST, WALK, STRETCH, TEA):  # REST is the behavioural fail-before case.
            with self.subTest(choice=choice):
                peer = Peer(gates=True)
                self.open_world(choice, peer)
                ranked = {row['id']: row for row in self.world.life.rank(self.mind)}
                offered = OFFERS if hasattr(presence.PacedMotionSession, 'set_rest') else {WALK, STRETCH}
                self.assertTrue(all(ranked[action]['blocked'] is None for action in offered | {TEA}))
                self.assertEqual(self.mind.mbti.energy, 80)
                if REST in offered:
                    self.assertAlmostEqual(ranked[REST]['factor'], .94)  # Sarah's MBTI, not neutral.
                if choice == TEA:
                    for _ in range(360):
                        if self.outcomes:
                            break
                        self.advance()
                    await asyncio.sleep(0)
                    self.assertEqual(self.outcomes, [(TEA, True)])
                    self.assertEqual(self.state['objects']['kettle']['cups'], 1)
                    self.assertEqual(peer.calls, [])
                else:
                    await reached(peer.first)
                    self.assertEqual(peer.calls[0][0], choice.removeprefix('desktop_'))
