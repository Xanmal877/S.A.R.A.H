"""Bounded, accelerated InnerLife ticks on the private KWin fixture."""
import argparse
from contextlib import ExitStack
import sys
import time
import uuid

import probe
from frame_layer import FrameLayer
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.store import initial_state
from prototypes.kde.presence import ActivitySession, fixture_mind
from prototypes.kde.rig import fixture_rig


class Ongoing(probe.Probe):
    def render(self):
        if not isinstance(self.marker, FrameLayer):
            return super().render()
        point = self.marker.position(self.attachment, self.monitor.get_geometry())
        self.marker.place(point)
        if point is not None:
            self.marker.window.queue_draw()
            print('layer: anchor origin', point, flush=True)

    def exercise_tick(self):
        try:
            if not self.counts['frame']:
                return True
            # A vanished peer must not be kept alive by a pending paint.
            self.trial.check_support()
            if self.failure:
                self.trial.tick(1)
                return True
            # Cold browser startup may span a timer interval. Wait for GTK's
            # paint callback, not another clock tick; Probe.run owns the deadline.
            if isinstance(self.marker, FrameLayer) and self.marker.painted != self.marker.frames:
                return True
            return self.advance()
        except Exception as exc:
            return self.finish(f'activity check failed: {exc}')

    def advance(self):
        session = self.trial
        state = session.state
        if self.step == 0:
            if state['world_seconds'] or self.commands:
                return self.finish('geometry drove a decision')
            session.tick(1)
            if self.failure:
                return True
            self.first = (state['activity'] or {}).get('action')
            if self.first != self.expected or session.contact != (self.first == 'window_seat'):
                return self.finish(f'unexpected initial activity or contact: {self.first}')
            self.attachment.selected = session.target
            self.render()
            self.initial_rect = self.attachment.rect
            self.step = 1
        elif self.step == 1:
            if self.marker.window.get_mapped() != session.contact:
                return self.finish('surface mapping disagrees with activity')
            if session.contact and isinstance(self.marker, FrameLayer):
                self.marker.check_draw()
            self.fixture.resize(480, 320)
            self.step = 2
        elif self.step == 2 and self.attachment.rect != self.initial_rect:
            if self.first == 'window_seat' and (not session.contact or 'follow' not in self.commands):
                return self.finish('lost support on resize')
            if session.contact and isinstance(self.marker, FrameLayer):
                self.marker.check_draw()
            self.step = 3
        elif self.step == 3:
            for _ in range(120):
                session.tick(1)
                if self.failure:
                    return True
                if state['history']:
                    break
            if self.attachment.selected != session.target:
                self.attachment.selected = session.target
                self.render()
            if state['history']:
                return self.check_completion()
        elif self.step == 4 and self.counts['lost']:
            return self.check_continuity()
        return True

    def check_completion(self):
        session = self.trial
        first = session.state['history'][0]
        if (first['action'] != self.first or not first['succeeded'] or session.contact
                or not session.state['objects']['support']['available']):
            return self.finish('activity failed or stayed pinned')
        if self.first == 'window_seat':
            if self.commands[-1:] != ['release'] or self.marker.window.get_visible():
                return self.finish('seat not voluntarily released')
        elif self.commands:
            return self.finish('moved despite choosing another activity')
        if isinstance(self.marker, FrameLayer):
            if self.marker.texture or self.marker.frames != self.marker.painted:
                return self.finish('stale texture or missed paint')
            print('frames painted:', self.marker.painted, flush=True)
        print('completed:', self.first, 'body:', self.commands, 'window still available:',
              session.state['objects']['support']['available'], flush=True)
        self.fixture.destroy()
        self.step = 4
        return True

    def check_continuity(self):
        session = self.trial
        session.disconnect()
        for _ in range(120):
            session.tick(1)
            if len(session.state['history']) > 1:
                second = session.state['history'][1]
                if second['action'] == 'window_seat' or session.contact or session.state['asked']:
                    return self.finish('unexpected support or request after disconnection')
                print('next outcome:', second['action'], second['succeeded'],
                      'simulated seconds:', session.state['world_seconds'], flush=True)
                return self.finish()
        return True

    def body_failed(self, reason):
        # Keep the private home ticking; Probe.run reports failure, not a pass.
        if self.failure is None:
            self.failure = reason
            print(reason, file=sys.stderr, flush=True)
        self.attachment.selected = None
        if isinstance(self.marker, FrameLayer):
            self.marker.clear()
        else:
            self.marker.place(None)

    def exercise_home(self, thirst, stack, frames):
        self.commands = []
        self.expected = 'make_tea' if thirst else 'window_seat'
        send = None
        if frames:
            self.marker.window.destroy()
            self.marker = FrameLayer(self.monitor)

        def exchange(op, ledge):
            nonlocal send
            start = time.monotonic()
            try:
                if send is None:
                    send = stack.enter_context(fixture_rig(frames=frames))
                receipt = send(op, ledge)
                if frames:
                    self.marker.receive(op, ledge, receipt)
            except (OSError, ValueError) as exc:
                self.body_failed(f'renderer transport failed during {op}: {exc}')
                raise
            if frames:
                print('diagnostic:', op, round(1000 * (time.monotonic() - start)), 'ms', flush=True)
            self.commands.append(op)
            return receipt

        def there():
            if send is None or send.there():
                return True
            self.body_failed('renderer peer exited while desktop support was available')
            return False

        exchange.there = there
        home = load_home()
        self.trial = ActivitySession(InnerLife(home, initial_state(home)), fixture_mind(thirst), exchange)
        try:
            self.run()
        finally:
            self.trial.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kwin-pid', type=int, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--ongoing', action='store_true')
    mode.add_argument('--ongoing-thirsty', action='store_true')
    mode.add_argument('--render', action='store_true')
    mode.add_argument('--render-thirsty', action='store_true')
    args = parser.parse_args()
    runtime = probe.isolated_runtime()
    nonce = uuid.uuid4().hex
    display, monitor = probe.configure_gtk(f'org.sarah.KdeFixture.run{nonce}')
    host = Ongoing(runtime, args.kwin_pid, nonce, display, monitor, True)
    try:
        with ExitStack() as stack:
            host.exercise_home(int(args.ongoing_thirsty or args.render_thirsty), stack,
                               args.render or args.render_thirsty)
    finally:
        host.close()


if __name__ == '__main__':
    main()
