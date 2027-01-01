"""Offline #176 regression: disposable home and registry, no desktop or sensors.

The real peer exits on EOF while its fixture context and geometry stay in place.
Requires local Node and Three; missing prerequisites are not a passing check.
"""
from contextlib import ExitStack, nullcontext
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from modules.bodies import SCREEN
from modules.bodies.model import Registry
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.store import initial_state
from modules.soul.mental_state.mental_state import MentalState
from prototypes.kde.presence import ActivitySession
from prototypes.kde.protocol import Attachment, Event
from prototypes.kde.rig import fixture_rig

FRAME = Event('frame', 1, (150, 220, 360, 240))
SEAT = 'window_seat'


def fixture_home():
    home = load_home()
    home['actions'] = {key: home['actions'][key] for key in ('nap', 'make_tea')}
    return home


def fixture_mind(thirst):
    mind = MentalState()
    mind.needs.from_dict(dict.fromkeys(mind.needs.to_dict(), 0.0))
    mind.needs.from_dict(dict(fatigue=.15, boredom=.4, thirst=thirst))
    mind.drives.from_dict(dict(rest=.6, social=0, explore=0, focus=0))
    return mind


class FakePeer:
    def __init__(self):
        self.alive = True
        self.calls = []

    def there(self):
        return self.alive

    def __call__(self, op, ledge):
        self.calls.append(op)
        if not self.alive:
            raise BrokenPipeError('fake peer exited')
        if op != 'sit':
            raise AssertionError(f'unexpected operation {op}')
        return dict(op=op, status='completed', ledgeId=ledge['id'], frame='stub frame',
                    contact=dict(x=ledge['x'] + ledge['width'] / 2, y=ledge['y'], z=0))


class PeerLoss(unittest.TestCase):
    def setUp(self):
        settings = ExitStack()
        self.addCleanup(settings.close)
        home = settings.enter_context(TemporaryDirectory())
        settings.enter_context(patch.dict(os.environ, {'HOME': home, 'SARAH_STATE_DIR': home}))
        self.registry = Registry()
        settings.enter_context(patch('prototypes.kde.rig.registry', self.registry))

    def session(self, send, *, thirst=0):
        home = fixture_home()
        session = ActivitySession(InnerLife(home, initial_state(home)), fixture_mind(thirst), send)
        session.update(FRAME)
        self.assertTrue(self.support(session)['available'])
        return session

    def support(self, session):
        return session.state['objects']['support']

    def start_seat(self, session):
        session.tick(1)
        self.assertEqual(session.state['activity']['action'], SEAT)
        self.assertEqual(session.state['activity']['progress'], 0)
        self.assertTrue(session.contact)
        self.assertEqual(session.target, FRAME.target)
        self.assertEqual(session.state['history'], [])
        return session.life.home['actions'][SEAT]['seconds']

    def assert_detached(self, session):
        self.assertFalse(session.contact)
        self.assertIsNone(session.target)
        self.assertFalse(self.support(session)['available'])
        self.assertNotEqual((session.state['activity'] or {}).get('action'), SEAT)
        self.assertNotIn(SEAT, session.state['plan'])
        self.assertNotIn(SEAT, session.state['tries'])
        self.assertNotIn(SEAT, session.state['last_done'])
        self.assertFalse(any(row['action'] == SEAT for row in session.state['history']))

    def test_real_peer_clean_exit_vetoes_last_second(self):
        with fixture_rig() as send:
            session = self.session(send)
            duration = self.start_seat(session)
            for _ in range(duration - 1):
                session.tick(1)
            self.assertEqual(session.state['activity']['progress'], duration - 1)
            self.assertEqual(session.state['history'], [])
            needs = session.mind.needs.to_dict()
            body, = self.registry.of('sarah')
            self.assertEqual(body.kind, SCREEN)
            self.assertTrue(body.there())
            body.holder.stdin.close()
            self.assertEqual(body.holder.wait(timeout=2), 0)
            self.assertFalse(body.there())
            session.tick(1)  # No geometry event, explicit disconnect or context exit.
            self.assertNotIn(SEAT, session.state['tries'], session.state['tries'])
            self.assert_detached(session)
            self.assertEqual(session.mind.needs.to_dict(), needs)
            self.assertEqual(session.state['world_seconds'], 1 + duration)
        self.assertEqual(self.registry.of('sarah'), [])

    def test_real_healthy_peer_credits_rest_and_releases(self):
        with fixture_rig() as send:
            session = self.session(send)
            duration = self.start_seat(session)
            for _ in range(duration):
                session.tick(1)
            self.assertEqual(session.state['tries'][SEAT], [True])
            self.assertEqual(session.state['last_done'][SEAT], 1 + duration)
            self.assertEqual(session.mind.needs.fatigue, 0)
            self.assertFalse(session.contact)
            self.assertIsNone(session.target)
            self.assertTrue(self.support(session)['available'])

    def test_dead_fake_peer_drops_pin_without_sending_or_reacquiring(self):
        peer = FakePeer()
        session = self.session(peer)
        self.start_seat(session)
        peer.alive = False
        session.tick(1)
        self.assert_detached(session)
        session.update(Event('frame', 2, FRAME.rect))
        session.tick(1)
        self.assert_detached(session)
        self.assertEqual(peer.calls, ['sit'])
        self.assertEqual(session.state['world_seconds'], 3)

    def test_dead_fake_peer_revokes_unpinned_support_but_tea_continues(self):
        peer = FakePeer()
        session = self.session(peer, thirst=1)
        session.tick(1)
        activity = session.state['activity']
        self.assertEqual(activity['action'], 'make_tea')
        self.assertFalse(session.contact)
        peer.alive = False
        session.tick(1)
        self.assert_detached(session)
        self.assertIs(session.state['activity'], activity)
        for _ in range(session.life.home['actions']['make_tea']['seconds'] + 10):
            session.tick(1)
        self.assertEqual([(row['action'], row['succeeded']) for row in session.state['history']],
                         [('make_tea', True)])
        self.assertEqual(peer.calls, [])

    def test_ongoing_hides_stale_layer_even_while_waiting_for_paint(self):
        # The host's script-local imports don't load GTK until configure_gtk.
        kde = Path(__file__).resolve().parent
        with patch.object(sys, 'path', [str(kde / 'tests'), str(kde), *sys.path]):
            from prototypes.kde.tests import ongoing

        peer = FakePeer()
        host = ongoing.Ongoing.__new__(ongoing.Ongoing)
        host.attachment, host.marker = Attachment(), Mock()
        host.monitor = Mock()
        host.monitor.get_geometry.return_value = Mock(width=1024, height=768)
        host.counts, host.step, host.failure = {'frame': 1}, 0, None

        def run():
            rig.assert_not_called()  # Still lazy even with a valid geometry event.
            host.attachment.update(FRAME)
            host.trial.update(FRAME)
            rig.assert_not_called()
            layer = host.marker
            layer.window = Mock()
            layer.frames = layer.painted = 0
            self.assertTrue(host.exercise_tick())
            rig.assert_called_once_with(frames=True)
            layer.window.show.assert_called_once()
            self.assertIsNotNone(layer.texture)
            self.assertEqual((layer.frames, layer.painted), (1, 0))

            peer.alive = False
            self.assertTrue(host.exercise_tick())  # No paint or new geometry.
            layer.window.hide.assert_called_once()
            self.assertIsNone(layer.texture)
            self.assertIsNone(host.attachment.selected)
            self.assert_detached(host.trial)
            self.assertEqual(peer.calls, ['sit'])
            self.assertIn('renderer peer exited', host.failure)
            self.assertEqual(host.trial.state['world_seconds'], 2)

        host.run = run
        with ExitStack() as stack:
            rig = stack.enter_context(patch.object(ongoing, 'fixture_rig', return_value=nullcontext(peer)))
            stack.enter_context(patch.object(ongoing, 'load_home', fixture_home))
            stack.enter_context(patch.object(ongoing, 'fixture_mind', fixture_mind))
            stack.enter_context(patch.object(ongoing.probe, 'GtkLayerShell', create=True))
            stack.enter_context(patch.object(ongoing.FrameLayer, '__init__', return_value=None))
            stack.enter_context(patch('frame_layer.decode', return_value=object()))
            host.exercise_home(0, stack, frames=True)


if __name__ == '__main__':
    unittest.main()
