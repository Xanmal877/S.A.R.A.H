# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Private, empty KWin output: identical opportunities, full home, different needs."""
import argparse
from contextlib import ExitStack
import time

import probe
from frame_layer import decode
from modules.inner_world.store import saved
from prototypes.kde.presence import confirmed_stretch
from prototypes.kde.rig import fixture_rig
from visit import Visit, require, run_visit


class MotionVisit(Visit):
    def __init__(self, monitor, stack, mode):
        super().__init__(monitor, stack)
        self.mode = mode
        self.heights = []

    def _receive(self, op, payload):
        if op != 'stretch':
            return super()._receive(op, payload)
        require(self.mode == 'stretch', 'unexpected stretch')
        if self.send is None:
            self.send = self.stack.enter_context(fixture_rig(frames=True))
        reply = self.send(op, payload)
        require(confirmed_stretch(reply, payload['id'], len(self.heights)), 'invalid wrist or foot support')
        layer = self.layer
        layer.texture = decode(reply.pop('frame'))
        layer.frames += 1
        self.heights.append(reply['handHeight'])
        layer.place((300 - 96, 660 - 224))
        layer.window.queue_draw()
        if self.started is None:
            self.started = time.monotonic()
        return reply

    def exercise(self, session, thirsty, tick):
        needs = session.mind.needs
        needs.from_dict(dict.fromkeys(needs.to_dict(), 0.0))
        needs.from_dict(dict(fatigue=.85 if self.mode == 'stretch' else .05,
                             boredom=.95 if self.mode == 'walk' else .20, thirst=int(thirsty)))
        session.set_stretch(True)

        def advance(seconds):
            tick(seconds)
            if self.layer.frames == 24:
                self.check_save()

        super().exercise(session, thirsty, advance)
        self.check_save()

    def check_save(self):
        state = saved('sarah')
        require('stretch_space' not in state['objects'], 'saved stretch grant')
        require((state['activity'] or {}).get('action') != 'desktop_stretch', 'saved transient pose')

    def check_result(self, session):
        if self.mode == 'walk':
            return super().check_result(session)
        require(self.layer.painted == 49 and not self.layer.window.get_mapped(), 'incomplete paint or departure')
        require(len(self.heights) == 49 and self.heights == self.heights[::-1], 'incomplete arm return')
        require(self.heights[0] < -.30 and self.heights[24] > .10, 'wrists never crossed head level')
        outcomes = [(item['action'], item['succeeded']) for item in session.state['history']]
        require(outcomes == [('desktop_stretch', True)], 'missing or duplicate stretch')
        print('desktop_stretch: 49 painted frames, hidden after leave, one outcome, wrist heights',
              [round(self.heights[i], 3) for i in (0, 24, 48)], round(time.monotonic() - self.started, 3), 's')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kwin-pid', type=int, required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ('walk', 'stretch', 'thirsty'):
        modes.add_argument('--motion-' + mode, dest='mode', action='store_const', const=mode)
    args = parser.parse_args()
    probe.isolated_runtime()
    _, monitor = probe.configure_gtk('org.sarah.PrivateMotion')
    bounds = monitor.get_geometry()
    require((bounds.width, bounds.height) == (1024, 768), 'unexpected private output')
    with ExitStack() as stack:
        visit = MotionVisit(monitor, stack, args.mode)
        try:
            run_visit(visit, args.mode == 'thirsty')
            visit.check_save()
        finally:
            visit.layer.window.destroy()


if __name__ == '__main__':
    main()
