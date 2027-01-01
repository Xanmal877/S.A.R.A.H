"""Private output only. No synthetic application window or KWin tracking script."""
import argparse
from contextlib import ExitStack
import time

import probe
from frame_layer import FrameLayer, decode
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.store import initial_state
from prototypes.kde.presence import ActivitySession, confirmed_walk, fixture_mind
from prototypes.kde.rig import fixture_rig


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


class Visit:
    def __init__(self, monitor, stack):
        self.stack = stack
        self.layer = FrameLayer(monitor)
        self.send = None
        self.positions = []
        self.left = False
        self.started = None

    def there(self):
        if self.send is None or self.send.there():
            return True
        self.layer.clear()
        return False

    def __call__(self, op, payload):
        if self.send is None:
            self.send = self.stack.enter_context(fixture_rig(frames=True))
        reply = self.send(op, payload)
        if op == 'leave':
            self.layer.clear()
            self.left = True
            return reply
        step = len(self.positions)
        require(op == 'walk' and confirmed_walk(reply, payload['id'], step), 'invalid walk sample')
        layer = self.layer
        layer.texture = decode(reply.pop('frame'))
        layer.frames += 1
        x = 300 + round(reply['distance'] * 100)
        self.positions.append(x)
        layer.place((x - 96, 660 - 224))
        layer.window.queue_draw()
        if self.started is None:
            self.started = time.monotonic()
        return reply

    def exercise(self, session, thirsty):
        session.set_walkway(True)
        require(self.send is None and not self.layer.window.get_mapped(), 'grant caused appearance')
        if thirsty:
            for _ in range(2000):
                session.tick(1)
                if session.state['history']:
                    break
            require(self.send is None and session.state['history'][0]['action'] == 'make_tea', 'unexpected visit')
            print('make_tea, no renderer started, no frames')
            return
        deadline = time.monotonic() + 33
        errors = []

        def advance():
            try:
                require(self.there() and time.monotonic() < deadline, 'lost renderer or timed out')
                if self.layer.frames != self.layer.painted:
                    return True
                if self.layer.frames:
                    self.layer.check_draw()
                session.tick(1 / 12)
                if not self.left:
                    require(not session.state['history'], 'walk credited before departure')
                    return True
            except Exception as exc:
                errors.append(exc)
            probe.Gtk.main_quit()
            return False

        probe.GLib.timeout_add(83, advance)
        probe.Gtk.main()
        if errors:
            raise errors[0]
        self.check_result(session)

    def check_result(self, session):
        require(self.positions == list(range(300, 541, 5)), 'missing steps or incorrect translation')
        require(self.layer.painted == 49 and not self.layer.window.get_mapped(), 'incomplete paint or departure')
        outcomes = [(item['action'], item['succeeded']) for item in session.state['history']]
        require(outcomes == [('desktop_walk', True)], 'missing or duplicate walk outcome')
        print('desktop_walk: 49 painted frames, x=300..540, hidden after leave, one outcome,',
              round(time.monotonic() - self.started, 3), 's from first placement to departure')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kwin-pid', type=int, required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--walk', action='store_true')
    modes.add_argument('--walk-thirsty', action='store_true')
    args = parser.parse_args()
    probe.isolated_runtime()
    _, monitor = probe.configure_gtk('org.sarah.PrivateWalk')
    bounds = monitor.get_geometry()
    require((bounds.width, bounds.height) == (1024, 768), 'unexpected private output')
    with ExitStack() as stack:
        visit = Visit(monitor, stack)
        home = load_home()
        session = ActivitySession(InnerLife(home, initial_state(home)), fixture_mind(int(args.walk_thirsty)), visit)
        try:
            visit.exercise(session, args.walk_thirsty)
        finally:
            session.stop()
            visit.layer.window.destroy()


if __name__ == '__main__':
    main()
