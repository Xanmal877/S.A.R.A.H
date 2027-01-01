# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Measure the uninterrupted and revoked rest on a private KWin output."""
import argparse
import asyncio
from contextlib import AsyncExitStack
from time import monotonic

import probe
from frame_layer import decode
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.inner_world.store import saved
from paced_visit import Output, grant_free
from prototypes.kde.presence import PacedMotionSession, confirmed_rest, fixture_mind
from visit import require


class RestOutput(Output):
    async def paint(self, op, payload, reply):
        step = len(self.paints)
        require(op == 'rest' and confirmed_rest(reply, payload['id'], step), 'unsupported rest frame')
        layer = self.layer
        layer.texture = decode(reply.pop('frame'))
        layer.frames += 1
        layer.place((300 - 96, 660 - 224))
        layer.window.queue_draw()
        while layer.painted != layer.frames:
            require(not self.cancelled and self.there(), 'lost body')
            pump()
            await asyncio.sleep(.002)
        layer.check_draw()
        self.paints.append(monotonic())


def pump():
    context = probe.GLib.MainContext.default()
    for _ in range(8):
        if not context.iteration(False):
            break


def check_projection():
    grant_free()
    state = saved('sarah')
    require('rest_space' not in state['objects'], 'persisted rest grant')
    require((state['activity'] or {}).get('action') != 'desktop_rest', 'persisted pose')


async def exercise(output):
    world = LiveWorld('sarah', load_home(), clock=monotonic)
    mind = fixture_mind(0)
    mind.needs.from_dict(dict.fromkeys(mind.needs.to_dict(), 0.0))
    mind.needs.from_dict(dict(fatigue=.62, boredom=.38, exhaustion=.90))
    before = mind.needs.to_dict()
    history = world.life.state['history']
    session = PacedMotionSession(world.life, mind, output, cancel=output.cancel,
                                 sleep=output.dwell, receipt_timeout=3.5)
    world.attach_session(session)
    held = 0
    try:
        session.set_walkway(True)
        session.set_stretch(True)
        session.set_rest(True)
        world.tick(mind)
        require(output.peer is None, 'grant forced appearance')
        for _ in range(23):
            await asyncio.sleep(1)
            pump()
            if output.error:
                raise output.error
            require(not history and before == mind.needs.to_dict(), 'transport awarded relief')
            if len(output.paints) == 25:
                output.layer.check_draw()
                require(output.layer.window.get_mapped() and output.there(), 'missing held pose')
                held += 1
                if held == 2 and output.mode == 'revoke':
                    session.revoke()
                    require(not output.layer.window.get_mapped(), 'delayed hide')
                    break
            world.tick(mind)
            require(not world.broken and not output.cancelled, 'interrupted unexpectedly')
            world.save()
            check_projection()
            if world.life.state['history']:
                break
        verify(output, world.life.state['history'], held, before, mind)
    finally:
        world.detach_session()
        await asyncio.wait_for(session.aclose(), 2)
        world.save()
    check_projection()
    restarted = LiveWorld('sarah', load_home())
    require(restarted.life.state['history'] == world.life.state['history'], 'history changed on restart')
    require('rest_space' not in restarted.life.state['objects'], 'rest grant survived restart')
    print('restart preserved history without grants')


def verify(output, history, held, before, mind):
    paints = output.paints
    require(not output.layer.window.get_mapped() and output.layer.painted == len(paints), 'bad departure')
    if output.mode == 'revoke':
        require(output.cancelled and not output.departed and len(paints) == 25, 'wrong interruption')
        require(not history and before == mind.needs.to_dict(), 'premature relief')
        print('revoked while lying down: 25 draws, immediate hide, no outcome or relief')
        return
    require(len(paints) == 49 and output.departed and held >= 10, 'incomplete rest')
    gap, elapsed = paints[25] - paints[24], output.departed - paints[0]
    require(12 <= gap < 16 and 16 <= elapsed < 20, 'incorrect static hold or elapsed time')
    require([(r['action'], r['succeeded']) for r in history] == [('desktop_rest', True)], 'wrong outcome')
    require(mind.needs.exhaustion < before['exhaustion'], 'no relief')
    print('rest: 49 draws, midpoint gap', round(gap, 3), 's; first paint to hide', round(elapsed, 3),
          's;', held, 'life checks in hold; one earned outcome')


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kwin-pid', type=int, required=True)
    flags = parser.add_mutually_exclusive_group(required=True)
    for flag in ('rest', 'rest-revoke'):
        flags.add_argument('--' + flag, action='store_const', dest='mode', const=flag.split('-')[-1])
    args = parser.parse_args()
    probe.isolated_runtime()
    _, monitor = probe.configure_gtk('org.sarah.PrivateRest')
    bounds = monitor.get_geometry()
    require((bounds.width, bounds.height) == (1024, 768), 'wrong output')
    async with AsyncExitStack() as stack:
        output = RestOutput(monitor, stack, args.mode)
        try:
            await exercise(output)
        finally:
            output.layer.window.destroy()


if __name__ == '__main__':
    asyncio.run(main())
