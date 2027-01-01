"""Disposable home activity with an optional desktop seat."""
import json
from math import isfinite
from pathlib import Path

from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.inner_world.store import initial_state
from modules.soul import bearing
from modules.soul.mental_state.mental_state import MentalState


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


def matched(receipt, op, target):
    return (isinstance(receipt, dict) and receipt.get('status') == 'completed'
            and receipt.get('op') == op and type(receipt.get('ledgeId')) is int
            and receipt['ledgeId'] == target)


def seat_action(home):
    data = json.loads(Path(__file__).with_name('seat.json').read_text(encoding='utf-8'))
    return dict(data, cell=home['start'])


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
    """Serial adapter for a disposable InnerLife and synchronous send(op, ledge).

    A transport can expose send.there() to revoke support when its peer exits.
    """

    MAX_STEP = 1.0

    def __init__(self, life, mind, send):
        self.life, self.mind, self.state = life, mind, life.state
        self._send = send
        self._stopped = False
        self._target = 0  # fixture IDs increase within one event stream
        self._lost = False
        self._ledge = self._pin = None
        seat = seat_action(life.home)
        self._seat = seat['id']
        life.home['actions'][self._seat] = seat
        self._support = self.state['objects'][seat['object']] = dict(available=False, contact=False)
        self._cancel_seat()

    @property
    def contact(self):
        return self._support['contact']

    @property
    def target(self):
        return self._pin

    def tick(self, seconds):
        if self._stopped:
            return
        if self.state['paused']:
            self._withdraw_support()
            return
        if not isfinite(seconds) or seconds <= 0:
            return
        self.check_support()
        self.life.tick(min(seconds, self.MAX_STEP), self.mind)
        activity = self.state['activity']
        if not activity or activity['action'] != self._seat:
            self._release()
        elif activity['phase'] == 'doing' and self._pin is None:
            if self._ledge is None:
                self._cancel_seat()
                return
            # The tick that chose the seat may already have advanced it. Only
            # time after measured contact counts toward the data's duration.
            activity['progress'] = 0.0
            self._pin = self._ledge['id']
            self._confirm_contact('sit')

    def update(self, event):
        """Accept validated fixture events; never advance the home clock here."""
        if (self._send is None or self._stopped or event.kind not in ('frame', 'hidden', 'lost')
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
        self.state['paused'] = True
        self._withdraw_support()

    def resume(self):
        self.state['paused'] = False

    def stop(self):
        self._stopped = True
        self._withdraw_support()

    def disconnect(self):
        self._send = None
        self._withdraw_support()

    def check_support(self):
        if self._ledge is not None or self._pin is not None:
            there = getattr(self._send, 'there', None)
            if there is not None and there() is False:
                self.disconnect()

    def _cancel_seat(self):
        if (self.state['activity'] or {}).get('action') == self._seat:
            self.state['activity'] = None
        if self._seat in self.state['plan']:
            self.state['plan'] = [step for step in self.state['plan'] if step != self._seat]
            self.state['promised'] = self.state['promised'] and bool(self.state['plan'])

    def _withdraw_support(self):
        self._ledge = None
        self._support['available'] = False
        self._cancel_seat()
        self._release()

    def _exchange(self, op, ledge):
        try:
            return self._send(op, dict(ledge) if ledge is not None else None)
        except (OSError, ValueError):
            self._send = None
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
