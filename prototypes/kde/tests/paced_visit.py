# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Private KWin only. The world ticks at 1 Hz even while the renderer is busy."""
import argparse
import asyncio
from contextlib import AsyncExitStack
from time import monotonic

import probe
from frame_layer import FrameLayer, decode
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.inner_world.store import saved
from prototypes.kde.presence import PacedMotionSession, confirmed_stretch, confirmed_walk, fixture_mind
from prototypes.kde.rig import paced_rig
from visit import check_save, require


class Output:
    def __init__(self, monitor, stack, mode):
        self.layer = FrameLayer(monitor)
        self.stack, self.mode = stack, mode
        self.peer = self.cancelled = self.departed = self.error = None
        self.paints, self.positions = [], []
        self.stalled = False

    def there(self):
        return self.peer is None or self.peer.there()

    def cancel(self, visit):
        self.cancelled = visit
        self.layer.clear()

    async def dwell(self, period):
        # Include rendering in this sample's interval, never borrow from a later one.
        await asyncio.sleep(max(period / 2, period - (monotonic() - self.sent)))

    async def __call__(self, op, payload):
        try:
            cold = self.peer is None
            if cold:
                self.peer = await self.stack.enter_async_context(paced_rig())
            self.sent = monotonic()
            async with asyncio.timeout(3 if cold else .5):
                reply = await self.peer(op, payload)
                require(self.cancelled is None and self.there(), 'stale renderer')
                if op == 'leave':
                    self.layer.clear()
                    require(not self.layer.window.get_mapped(), 'departure did not hide')
                    self.departed = monotonic()
                elif self.mode == 'stall' and payload['step'] == 8:
                    self.stalled = True
                    await asyncio.sleep(2)  # Deliberately withhold this frame from GTK.
                else:
                    await self.paint(op, payload, reply)
                    if cold:
                        self.sent = self.paints[0]
                return reply
        except Exception as exc:
            self.error = exc
            raise

    async def paint(self, op, payload, reply):
        expected = 'walk' if self.mode == 'walk' else 'stretch'
        verify = confirmed_walk if op == 'walk' else confirmed_stretch
        require(op == expected and verify(reply, payload['id'], len(self.paints)), 'bad sample')
        layer = self.layer
        layer.texture = decode(reply.pop('frame'))
        layer.frames += 1
        x = 300 + round(reply.get('distance', 0) * 100)
        layer.place((x - 96, 660 - 224))
        layer.window.queue_draw()
        context = probe.GLib.MainContext.default()
        while layer.painted != layer.frames:
            require(self.cancelled is None and self.there(), 'invalidated during draw')
            for _ in range(8):
                if not context.iteration(False):
                    break
            await asyncio.sleep(.002)
        layer.check_draw()
        self.positions.append(x)
        self.paints.append(monotonic())


def grant_free():
    check_save()
    state = saved('sarah')
    require('stretch_space' not in state['objects'], 'saved stretch grant')
    require((state['activity'] or {}).get('action') != 'desktop_stretch', 'saved active stretch')


def verify_result(output, history, ticks):
    require(not output.layer.window.get_mapped(), 'still mapped')
    require(output.layer.painted == len(output.paints), 'unaccounted draw')
    outcomes = [(item['action'], item['succeeded']) for item in history]
    if output.mode == 'thirsty':
        require(not output.paints and output.peer is None and outcomes == [('make_tea', True)], 'unexpected visit')
        print('make_tea: zero peers, zero frames (accelerated home clock)')
        return
    if output.mode in ('revoke', 'stall'):
        require(not outcomes and output.cancelled and not output.departed, 'interruption earned an outcome')
        require(0 < len(output.paints) < 49, 'did not interrupt a visible visit')
        if output.mode == 'stall':
            require(output.stalled and isinstance(output.error, TimeoutError) and len(output.paints) == 8,
                    'wrong fault or sample')
        print(output.mode, len(output.paints), 'painted then hidden, no outcome')
        return
    require(output.departed and not output.cancelled and len(output.paints) == 49, 'missing frames')
    require(outcomes == [('desktop_' + output.mode, True)], 'incorrect outcome')
    expected = list(range(300, 541, 5)) if output.mode == 'walk' else [300] * 49
    require(output.positions == expected, 'wrong frame positions')
    elapsed = output.departed - output.paints[0]
    require(4 <= elapsed < 8 and 4 <= ticks <= 9, 'wrong cadence')
    print(output.mode, '49 draws, first paint to hide', round(elapsed, 3), 's,', ticks,
          'life ticks after choice, one outcome')


async def exercise(output):
    mode = output.mode
    thirsty = mode == 'thirsty'
    now = 0
    world = LiveWorld('sarah', load_home(), clock=(lambda: now) if thirsty else monotonic)
    mind = fixture_mind(int(thirsty))
    mind.needs.from_dict(dict.fromkeys(mind.needs.to_dict(), 0.0))
    mind.needs.from_dict(dict(fatigue=.05 if mode in ('walk', 'thirsty') else .85,
                             boredom=.95 if mode == 'walk' else .20, thirst=int(thirsty)))
    session = PacedMotionSession(world.life, mind, output, cancel=output.cancel,
                                 sleep=output.dwell, receipt_timeout=3.5)
    world.attach_session(session)
    history = lambda: world.life.state['history']
    try:
        session.set_walkway(True)
        session.set_stretch(True)
        world.tick(mind)
        require(not output.peer and not output.layer.frames, 'grant caused appearance')
        for ticks in range(2000 if thirsty else 10):
            now += 1
            await asyncio.sleep(0 if thirsty else 1)
            if output.error is not None and not output.stalled:
                raise output.error
            if mode == 'revoke' and output.paints and not output.cancelled:
                session.revoke()
                require(not output.layer.window.get_mapped(), 'delayed hide')
                continue
            require(not history(), 'worker advanced the home')
            world.tick(mind)
            require(not world.broken, 'home failed')
            grant_free()
            if history() or output.cancelled:
                break
        verify_result(output, history(), ticks)
    finally:
        world.detach_session()
        await asyncio.wait_for(session.aclose(), 2)
        world.save()
    grant_free()
    restart = LiveWorld('sarah', load_home())
    require(restart.life.state['history'] == history(), 'restart changed history')
    grant_free()
    print('restart preserved history only; no desktop grant')


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kwin-pid', type=int, required=True)
    flags = parser.add_mutually_exclusive_group(required=True)
    for mode in ('walk', 'stretch', 'thirsty', 'revoke', 'stall'):
        flags.add_argument('--paced-' + mode, dest='mode', action='store_const', const=mode)
    args = parser.parse_args()
    probe.isolated_runtime()
    _, monitor = probe.configure_gtk('org.sarah.PrivatePaced')
    bounds = monitor.get_geometry()
    require((bounds.width, bounds.height) == (1024, 768), 'wrong output')
    async with AsyncExitStack() as stack:
        output = Output(monitor, stack, args.mode)
        try:
            await exercise(output)
        finally:
            output.layer.window.destroy()


if __name__ == '__main__':
    asyncio.run(main())
