"""One unprompted decision in a disposable copy of the simulated home."""
import json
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
    return (receipt.get('status') == 'completed' and receipt.get('op') == op
            and type(receipt.get('ledgeId')) is int and receipt['ledgeId'] == ledge['id']
            and all(type(point.get(k)) in (int, float) and abs(point[k] - v) <= .0001
                    for k, v in expected.items()))


class Trial:
    def __init__(self, thirst, send):
        home = load_home()
        seat = json.loads(Path(__file__).with_name('seat.json').read_text(encoding='utf-8'))
        home['actions'][seat['id']] = dict(seat, cell=home['start'])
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
