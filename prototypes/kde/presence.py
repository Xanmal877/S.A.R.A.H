"""Disposable home activity with optional desktop attendance."""
import asyncio
import json
import logging
from itertools import count
from math import isfinite
from pathlib import Path
from time import monotonic

from modules.inner_world import experience
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife, pending
from modules.inner_world.store import HISTORY_LIMIT, initial_state
from modules.soul import bearing
from modules.soul.mental_state.mental_state import MentalState

logger = logging.getLogger(__name__)


def fixture_mind(thirst):
    mind = MentalState()
    mind.mbti.from_dict(bearing.load_soul('sarah')['mbti'])
    mind.drives.rest = .6
    mind.drives.social = mind.drives.explore = mind.drives.focus = .1
    mind.needs.fatigue = .15
    mind.needs.boredom = .4
    mind.needs.hunger = 0
    mind.needs.thirst = thirst
    return mind


def ledge_for(event):
    if event.kind != 'frame':
        return None
    x, y, width, _ = event.rect
    # One 1024x768 test output, 100 logical pixels per rig unit, Y up.
    if width < 45 or x < 0 or x + width > 1024 or not 0 <= y <= 747:
        return None
    return dict(id=event.target, x=x/100, y=-y/100, z=0, width=width/100)


def confirmed(receipt, op, ledge):
    if not isinstance(receipt, dict) or not isinstance(receipt.get('contact'), dict):
        return False
    point = receipt['contact']
    expected = dict(x=ledge['x'] + ledge['width']/2, y=ledge['y'], z=0)
    return (matched(receipt, op, ledge['id'])
            and all(type(point.get(k)) in (int, float) and abs(point[k]) <= 32768
                    and abs(point[k] - v) <= .0001
                    for k, v in expected.items()))


def matched(receipt, op, target, *, key='ledgeId'):
    return (isinstance(receipt, dict) and receipt.get('status') == 'completed'
            and receipt.get('op') == op and type(receipt.get(key)) is int
            and receipt[key] == target)


def _confirmed_leave(receipt, visit):
    return matched(receipt, 'leave', visit, key='id') and 'frame' not in receipt


def _grounded_sample(receipt, op, visit, step):
    return (matched(receipt, op, visit, key='id') and type(receipt.get('step')) is int
            and receipt['step'] == step and receipt.get('grounded') is True)


def confirmed_walk(receipt, visit, step):
    expected = step / 20
    return (_grounded_sample(receipt, 'walk', visit, step)
            and type(receipt.get('distance')) in (int, float)
            and expected - .0001 <= receipt['distance'] <= expected + .0001)


def confirmed_stretch(receipt, visit, step):
    if type(step) is not int or not 0 <= step <= 48 or not _grounded_sample(receipt, 'stretch', visit, step):
        return False
    height = receipt.get('handHeight')
    if type(height) not in (int, float) or not -1.5 <= height <= 1:
        return False
    if step == 24:
        return height > .10
    if step in (0, 48):
        return height < -.30
    return True


def confirmed_rest(receipt, visit, step):
    """Check relative joint heights from the normalized recline rig."""
    if type(step) is not int or not 0 <= step <= 48 or not _grounded_sample(receipt, 'rest', visit, step):
        return False
    floor, head_up, hip_up, epsilon = .03, 1.59, .90, 1e-6
    head, hips = receipt.get('headHeight'), receipt.get('hipHeight')
    # These bounds also reject NaN, infinity and oversized integers.
    if not (type(head) in (int, float) and floor - epsilon <= head <= head_up + epsilon
            and type(hips) in (int, float) and floor - epsilon <= hips <= hip_up + epsilon
            and head >= hips - epsilon):
        return False
    if step in (0, 48):
        return head_up - epsilon <= head and hip_up - epsilon <= hips
    if 12 <= step <= 36 and hips > floor + epsilon:
        return False
    return step != 24 or head <= floor + epsilon


def seat_action(home):
    data = json.loads(Path(__file__).with_name('seat.json').read_text(encoding='utf-8'))
    return dict(data, cell=home['start'])


def _matches_success(row, label, notices):
    if row.get('succeeded') is not True or row.get('label') != label:
        return False
    noticed = row.get('noticed')
    if noticed in notices:
        return True
    expected = row.get('expected')
    if type(expected) not in (int, float) or not 0 < expected < 1 or 1 - expected <= experience.SURPRISE:
        return False
    suffix = f' That surprised her: she had given it {expected:.0%}.'
    return any(noticed == notice + suffix for notice in notices)


def _restore_activity_learning(state, actions):
    """Recover score inputs only from successes in the retained history tail.

    Older outcomes and unsuccessful attempts cannot be recovered here; existing
    live learning wins. This does not restore or offer any opportunity.
    """
    learned = {'last_done': {}, 'tries': {}, 'familiar': {}}
    candidates = {
        action['id']: (action['label'], tuple(outcome['notices'] for outcome in action['outcomes']
                                              if outcome['succeeded'] is True))
        for action in actions if any(action['id'] not in state[key] for key in learned)
    }
    if not candidates:
        return
    for row in state['history'][-HISTORY_LIMIT:]:
        if not isinstance(row, dict):
            continue
        action_id, at = row.get('action'), row.get('at')
        if not isinstance(action_id, str) or action_id not in candidates:
            continue
        if (type(at) not in (int, float) or not 0 <= at <= state['world_seconds']
                or at <= learned['last_done'].get(action_id, -1)
                or not _matches_success(row, *candidates[action_id])):
            continue
        experience.record(learned, action_id, True, at)
        learned['last_done'][action_id] = at
    for key, entries in learned.items():
        for action_id, entry in entries.items():
            state[key].setdefault(action_id, entry)


class Trial:
    def __init__(self, thirst, send):
        home = load_home()
        seat = seat_action(home)
        home['actions'][seat['id']] = seat
        self.state = initial_state(home)
        self.support = self.state['objects']['support'] = dict(available=False, contact=False)
        self.life = InnerLife(home, self.state)
        self.mind = fixture_mind(thirst)
        self.send = send
        self.target = None
        self.choice = None
        self.receipts = []

    @property
    def contact(self):
        return self.support['contact']

    def update(self, event):
        if self.send is None:
            return
        ledge = ledge_for(event)
        if self.target is None:
            if event.kind != 'frame':
                return
            self.target = event.target
            self.support['available'] = ledge is not None
            self.life.tick(.1, self.mind)
            self.choice = (self.state['activity'] or {}).get('action')
            if self.choice != 'window_seat':
                return
            op = 'sit'
        elif not self.contact:
            if event.target == self.target and not ledge:
                self.support['available'] = False
            return
        else:
            if event.target != self.target:
                if event.kind != 'frame':
                    return
                ledge = None
            op = 'follow'
        try:
            receipt = self.send(op, ledge)
        except (OSError, ValueError):
            self.disconnect()
            return
        self.receipts.append(receipt)
        self.support['contact'] = ledge is not None and confirmed(receipt, op, ledge)
        if not self.contact:
            self.disconnect()

    def disconnect(self):
        self.send = None
        self.support.update(available=False, contact=False)
        if (self.state['activity'] or {}).get('action') == 'window_seat':
            self.state['activity'] = None
        self.state['plan'] = [step for step in self.state['plan'] if step != 'window_seat']


class ActivitySession:
    """Serial adapter for one isolated InnerLife and synchronous send(op, payload).

    A transport can expose send.there() to revoke support when its peer exits.
    """

    MAX_STEP = 1.0
    VISIT_STEPS = WALK_STEPS = 48
    _visit_ids = count(1)  # Do not reuse a visit ID when reattaching in this process.
    _motion_validators = (('walk', confirmed_walk), ('stretch', confirmed_stretch))

    def __init__(self, life, mind, send, *, _with_seat=True):
        seat = seat_action(life.home) if _with_seat else None
        self._motions = {}
        for op, verify in self._motion_validators:
            action = json.loads(Path(__file__).with_name(f'{op}.json').read_text(encoding='utf-8'))
            self._motions[action['id']] = (op, action, verify)
        self._seat = seat['id'] if seat is not None else None
        self._motion_objects = tuple(action['object'] for _, action, _ in self._motions.values())
        self._objects = self._motion_objects + ((seat['object'],) if seat is not None else ())
        actions, objects = life.home['actions'], life.state['objects']
        if (self._seat in actions or self._motions.keys() & actions.keys()
                or set(self._objects) & objects.keys()):
            raise ValueError('Inner life already has desktop opportunities')
        bundled = [action for _, action, _ in self._motions.values()]
        if seat is not None:
            bundled.append(seat)
        _restore_activity_learning(life.state, bundled)
        self.life, self.mind, self.state = life, mind, life.state
        self._send = send
        self._stopped = False
        self._target = 0  # fixture IDs increase within one event stream
        self._lost = False
        self._ledge = self._pin = None
        self._support = None
        for key in self._motion_objects:
            objects[key] = dict(available=False, confirmed=False)
        self._visit = None  # The first field is the selected activity record.
        self._elapsed = 0.0
        if seat is not None:
            actions[self._seat] = seat
            self._support = objects[seat['object']] = dict(available=False, contact=False)
            self._cancel_activity(self._seat)

    def set_walkway(self, available):
        """Offer the private output to the planner; pause revokes the offer."""
        self._offer('desktop_walk', available)

    def set_stretch(self, available):
        """Independently offer space to stretch; the planner may decline."""
        self._offer('desktop_stretch', available)

    def _offer(self, action_id, available):
        if self._stopped:
            return
        _, action, _ = self._motions[action_id]
        support = self.state['objects'][action['object']]
        if available is True:
            if self._send is not None and not self.state['paused']:
                support['available'] = True
                action['cell'] = tuple(self.state['position'])
                self.life.home['actions'][action_id] = action
        else:
            support.update(available=False, confirmed=False)
            self._cancel_activity(action_id)
            self.life.home['actions'].pop(action_id, None)
            if self._visit is not None and self._visit[0]['action'] == action_id:
                self._leave_visit()

    @property
    def contact(self):
        return self._support is not None and self._support['contact']

    @property
    def target(self):
        return self._pin

    def tick(self, seconds):
        if self._stopped:
            return
        if self.state['paused']:
            self.pause()
            return
        self.check_support()
        if not isfinite(seconds) or seconds <= 0:
            return
        seconds = min(seconds, self.MAX_STEP)
        if self._visit is not None and self._tick_visit(seconds):
            return
        if self._stopped or self.state['paused']:
            self.revoke()
            return
        for _, action, _ in self._motions.values():
            if self.state['objects'][action['object']]['available']:
                action['cell'] = tuple(self.state['position'])
        self.life.tick(seconds, self.mind)
        if self._stopped or self.state['paused']:
            self.revoke()
            return
        activity = self.state['activity']
        if not activity or activity['action'] != self._seat:
            if self._support is not None:
                self._release()
            if (activity is not None and self.state['activity'] is activity
                    and activity['action'] in self._motions and activity['phase'] == 'doing'):
                self._begin_visit(activity)
        elif activity['phase'] == 'doing' and self._pin is None:
            if self._ledge is None:
                self._cancel_activity(self._seat)
                return
            # The tick that chose the seat may already have advanced it. Only
            # time after measured contact counts toward the data's duration.
            activity['progress'] = 0.0
            self._pin = self._ledge['id']
            self._confirm_contact('sit')

    def _begin_visit(self, activity):
        self._elapsed = activity['progress'] = 0.0
        if not self._sample_visit(activity, next(self._visit_ids), 0):
            self._offer(activity['action'], False)

    def _tick_visit(self, seconds):
        activity, visit, step = self._visit
        action_id = activity['action']
        _, action, _ = self._motions[action_id]
        interval = action['seconds'] / self.VISIT_STEPS
        if self.state['activity'] is not activity or pending(self.state):
            self._offer(action_id, False)
            return False
        if step == self.VISIT_STEPS:
            # The previous tick returned with the final frame still visible.
            if not self._leave_visit():
                return False
            self.check_support()
            support = self.state['objects'].get(action['object'])
            if (self.state['activity'] is activity and support and support['available']
                    and not self.state['paused'] and not pending(self.state)):
                support['confirmed'] = True
                try:
                    self.life.tick(interval, self.mind)
                finally:
                    support['confirmed'] = False
            elif not self._stopped:
                self._offer(action_id, False)
            return True
        # Never burst through frames to catch up with a late caller.
        self._elapsed += min(seconds, interval)
        if self._elapsed + 1e-9 < interval:
            return True
        self._elapsed = max(0.0, self._elapsed - interval)
        if not self._sample_visit(activity, visit, step + 1):
            self._offer(action_id, False)
            return False
        if step + 1 < self.VISIT_STEPS:
            self.life.tick(interval, self.mind)
        return True

    def _sample_visit(self, activity, visit, step):
        op, _, verify = self._motions[activity['action']]
        sample = self._visit = (activity, visit, step)
        # The host has already validated and consumed the image from this reply.
        receipt = self._exchange(op, {'id': visit, 'step': step})
        return (self._visit is sample and self.state['activity'] is activity
                and not self.state['paused'] and not pending(self.state) and verify(receipt, visit, step))

    def _leave_visit(self):
        active, self._visit = self._visit, None
        if active is None or self._send is None:
            return False
        _, visit, _ = active
        receipt = self._exchange('leave', {'id': visit})
        if _confirmed_leave(receipt, visit):
            return True
        self.disconnect()
        return False

    def update(self, event):
        """Accept validated fixture events; never advance the home clock here."""
        if (self._support is None or self._send is None or self._stopped
                or event.kind not in ('frame', 'hidden', 'lost')
                or event.target < self._target):
            return
        if event.target > self._target:
            self._target, self._lost = event.target, False
            self._withdraw_support()
        if event.kind == 'lost':
            self._lost = True
        ledge = None if self._lost or self.state['paused'] else ledge_for(event)
        if ledge is None or self._send is None:
            self._withdraw_support()
        elif ledge != self._ledge:
            self._ledge = ledge
            self._support['available'] = True
            if self._pin is not None:
                self._confirm_contact('follow')

    def pause(self):
        if not self._stopped:
            self.state['paused'] = True
            self.revoke()

    def resume(self):
        if not self._stopped:
            self.state['paused'] = False

    def revoke(self):
        """Withdraw desktop offers without changing the owner's home pause flag."""
        if not self._stopped:
            for action_id in self._motions:
                self._offer(action_id, False)
            self._withdraw_support()

    def stop(self):
        if self._stopped:
            return
        self.revoke()
        self._stopped = True
        self._send = None
        if self._seat is not None:
            self.life.home['actions'].pop(self._seat, None)
        for key in self._objects:
            self.state['objects'].pop(key, None)

    def disconnect(self):
        self._send = None
        self.revoke()

    def check_support(self):
        if (self._ledge is not None or self._pin is not None
                or any(self.state['objects'].get(key, {}).get('available') for key in self._motion_objects)):
            try:
                there = getattr(self._send, 'there', None)
                if there is None or there() is not False:
                    return
            except Exception:  # noqa: BLE001 - failure in the fixture transport revokes its offer
                pass
            self.disconnect()

    def _cancel_activity(self, action):
        if (self.state['activity'] or {}).get('action') == action:
            self.state['activity'] = None
        if action in self.state['plan']:
            self.state['plan'] = [step for step in self.state['plan'] if step != action]
            self.state['promised'] = self.state['promised'] and bool(self.state['plan'])

    def _withdraw_support(self):
        if self._support is None:
            return
        self._ledge = None
        self._support['available'] = False
        self._cancel_activity(self._seat)
        self._release()

    def _exchange(self, op, payload):
        try:
            return self._send(op, dict(payload) if payload is not None else None)
        except Exception:  # noqa: BLE001 - failure in the fixture transport revokes its offer
            self.disconnect()
            return None

    def _confirm_contact(self, op):
        self._support['contact'] = False
        if confirmed(self._exchange(op, self._ledge), op, self._ledge):
            self._support['contact'] = True
        else:
            self._withdraw_support()

    def _release(self):
        pin, self._pin = self._pin, None
        self._support['contact'] = False
        if pin is not None and self._send is not None:
            receipt = self._exchange('release', None)
            if not matched(receipt, 'release', pin) or receipt.get('contact') is not None:
                self.disconnect()


class _MotionPlayback:
    """A task's transport scope. It has no reference to the life, mind, or activity."""

    INTERVAL = 1 / 12
    DEADLINE = 8.0

    def __init__(self, visit, cancel):
        self.visit, self._cancel = visit, cancel

    def hide(self):
        cancel, self._cancel = self._cancel, None
        if cancel is not None:
            try:
                cancel(self.visit)
            except Exception as exc:  # An already-dead host must not break the life clock.
                logger.warning('Private motion cancellation failed: %s', type(exc).__name__)

    async def run(self, op, verify, steps, send, sleep, receipt_timeout, *, seconds, pause_sleep):
        hold = max(0.0, seconds - steps * self.INTERVAL)
        completed = False
        try:
            async with asyncio.timeout(self.DEADLINE + hold) as deadline:
                for step in range(steps + 2):
                    if self._cancel is None or deadline.expired():
                        return False
                    leaving = step > steps
                    request = {'id': self.visit}
                    if not leaving:
                        request['step'] = step
                    async with asyncio.timeout(receipt_timeout) as response:
                        receipt = await send('leave' if leaving else op, request)
                    if self._cancel is None or response.expired() or deadline.expired():
                        return False
                    if leaving:
                        completed = _confirmed_leave(receipt, self.visit)
                        return completed
                    if not verify(receipt, self.visit, step) or 'frame' in receipt:
                        return False
                    await sleep(self.INTERVAL)  # No catch-up bursts after a slow frame.
                    if hold and step == steps // 2:
                        # Keep the painted midpoint; the host's frame dwell cannot pay for this hold.
                        await pause_sleep(hold)
        except Exception:  # Timeout or transport loss is not a life outcome.
            return False
        finally:
            if not completed:
                self.hide()


class PacedMotionSession(ActivitySession):
    """Opt-in motion-only session for LiveWorld on a running asyncio loop.

    Async send(op, payload) returns only after the host consumes and paints
    the frame (no frame bytes in the receipt) or hides the layer for leave.
    Synchronous cancel(visit_id) must hide and invalidate that ID immediately,
    including any late host work. Both hooks must be nonblocking; send and
    injected sleeps must propagate cancellation. sleep is the per-frame dwell;
    pause_sleep is the extra midpoint hold, independent of render compensation.
    On peer loss call disconnect() on the same loop. After world.detach_session(),
    await session.aclose().
    """

    _motion_validators = ActivitySession._motion_validators + (('rest', confirmed_rest),)

    def __init__(self, life, mind, send, *, cancel, sleep=asyncio.sleep,
                 clock=monotonic, receipt_timeout=.5, pause_sleep=asyncio.sleep):
        if not all(map(callable, (send, cancel, sleep, clock, pause_sleep))):
            raise TypeError('Private motion requires host hooks and timing callables')
        if not 0 < receipt_timeout <= _MotionPlayback.DEADLINE:
            raise ValueError('Invalid private motion receipt timeout')
        super().__init__(life, mind, send, _with_seat=False)
        self._cancel_host, self._sleep, self._clock = cancel, sleep, clock
        self._pause_sleep = pause_sleep
        self._receipt_timeout = receipt_timeout
        self._task = None

    def set_rest(self, available):
        """Offer a private place to lie down; the same life may choose something else."""
        self._offer('desktop_rest', available)

    def _begin_visit(self, activity):
        action_id = activity['action']
        if pending(self.state) or (self._task is not None and not self._task.done()):
            self._offer(action_id, False)
            return
        loop = asyncio.get_running_loop()
        op, action, verify = self._motions[action_id]
        playback = _MotionPlayback(next(self._visit_ids), self._cancel_host)
        self._visit = (activity, playback, self._clock())
        activity['progress'] = 0.0  # The choosing tick predates the visit.
        self._task = loop.create_task(playback.run(op, verify, self.VISIT_STEPS,
                                                  self._send, self._sleep, self._receipt_timeout,
                                                  seconds=action['seconds'], pause_sleep=self._pause_sleep))

    def _tick_visit(self, seconds):
        active = self._visit
        activity, _, started = active
        action_id = activity['action']
        if self.state['activity'] is not activity or pending(self.state):
            self._offer(action_id, False)
            return False
        done = self._task.done()
        if done and (self._task.cancelled() or not self._task.result()):
            self.disconnect()
            return False
        _, action, _ = self._motions[action_id]
        confirmed = done and self._clock() - started >= action['seconds']
        # Reserve the last life tick for a confirmed visit; do not bank time.
        step = seconds if confirmed else min(seconds, action['seconds'] - self.MAX_STEP - activity['progress'])
        if step > 0:
            support = self.state['objects'][action['object']]
            support['confirmed'] = confirmed
            try:
                self.life.tick(step, self.mind)
            finally:
                support['confirmed'] = False
            if self._visit is active and self.state['activity'] is not activity:
                self._visit = None
        return True

    def _leave_visit(self):
        active, self._visit = self._visit, None
        if active is not None:
            self._task.cancel()
            active[1].hide()

    async def aclose(self):
        self.stop()
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
