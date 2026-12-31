

from contextlib import contextmanager
from datetime import datetime
import sys


def _same_kind(default, value) -> bool:
    """Numbers stay finite numbers; anything else keeps its type."""
    if isinstance(default, (int, float)) and not isinstance(default, bool):
        # The comparison also refuses NaN, infinity and a whole number no float can hold.
        return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) <= sys.float_info.max
    return isinstance(value, type(default))


class DictAttrsMixin:
    """Restores this instance's own fields from a saved dict. A key that is not
    a field, or a value of the wrong kind (text for a number, NaN), keeps the
    default, so a damaged save cannot stop the character starting."""

    def from_dict(self, saved: dict):
        if not isinstance(saved, dict):
            return
        for key, value in saved.items():
            if key in vars(self) and _same_kind(getattr(self, key), value):
                setattr(self, key, value)


class NeedsModule(DictAttrsMixin):
    def __init__(self):
        self.hunger = 0.5
        self.thirst = 0.5
        self.fatigue = 0.5
        self.bladder = 0.5
        self.warmth = 0.5
        self.comfort = 0.5
        self.hygiene = 0.5
        self.pain = 0.0
        self.sanity = 1.0
        self.morale = 0.5
        self.boredom = 0.0
        self.loneliness = 0.0
        self.toxicity = 0.0
        self.corruption = 0.0
        self.exhaustion = 0.0

    # Per-second drift applied by tick(). Positive values rise toward 1.0
    # (needs building up), negative values fall toward 0.0 (upkeep decaying).
    # Ported from Autumn's Dungeoneering (NeedsModule.gd).
    TICK_RATES = {
        "hunger": 0.0008, "thirst": 0.0012,
        "fatigue": 0.0005, "bladder": 0.0010,
        "warmth": -0.0003, "comfort": -0.0002,
        "hygiene": -0.0002, "pain": -0.0010,
        "sanity": 0.0001, "morale": 0.0,
        "boredom": 0.0006, "loneliness": 0.0004,
        "toxicity": -0.0005, "corruption": -0.00005,
        "exhaustion": 0.0002,
    }

    def startup(self, existing_save: dict = {}):
        self.from_dict(existing_save)

    def tick(self, delta: float):
        for key, rate in self.TICK_RATES.items():
            value = getattr(self, key) + rate * delta
            setattr(self, key, max(0.0, min(1.0, value)))

    def to_dict(self) -> dict:
        return {
            "hunger": self.hunger, "thirst": self.thirst, "fatigue": self.fatigue,
            "bladder": self.bladder, "warmth": self.warmth, "comfort": self.comfort,
            "hygiene": self.hygiene, "pain": self.pain, "sanity": self.sanity,
            "morale": self.morale, "boredom": self.boredom, "loneliness": self.loneliness,
            "toxicity": self.toxicity, "corruption": self.corruption, "exhaustion": self.exhaustion,
        }

class DrivesModule(DictAttrsMixin):
    def __init__(self):
        self.stress = 0.0
        self.anxiety = 0.0
        self.social_need = 0.5
        self.recreation = 0.5
        self.purpose = 0.5
        self.spirituality = 0.5
        self.competence = 0.5
        self.wonder = 0.5  # how much there was to find out lately; the part of explore that events move
        self.effort = 0.0  # how much she worked lately; the part of rest that events move
        self.aggression = 0.5
        self.retreat = 0.5
        self.social = 0.5
        self.rest = 0.5
        self.explore = 0.5
        self.focus = 0.5

    # Per-second drift applied to the psychological inputs by tick().
    # Ported from Autumn's Dungeoneering (DrivesModule.gd).
    TICK_RATES = {
        "stress": -0.0004,
        "anxiety": -0.0003,
        "spirituality": 0.00005,
    }
    # Where a drive comes to rest and how many hours half of the way there takes. Time alone never fills
    # one of these: how far it is from its rest says what happened lately (#165).
    RESTS = {"purpose": (0.85, 12.0), "competence": (0.5, 72.0), "wonder": (0.5, 24.0),
             "social_need": (0.85, 24.0), "recreation": (0.75, 24.0), "effort": (0.0, 8.0)}
    TICKED_PER_HOUR = 360.0  # the daemon ticks 0.1 for each second it runs; the hours above are real ones

    def startup(self, existing_save: dict = {}, needs=None, mbti=None):
        self.from_dict(existing_save)
        self.calculate_all(needs, mbti)

    def from_dict(self, saved: dict):
        super().from_dict(saved)
        for key in (*self.TICK_RATES, *self.RESTS):
            setattr(self, key, max(0.0, min(1.0, getattr(self, key))))

    def tick(self, delta: float, needs=None, mbti=None):
        for key, rate in self.TICK_RATES.items():
            value = getattr(self, key) + rate * delta
            setattr(self, key, max(0.0, min(1.0, value)))
        for key, (rest, hours) in self.RESTS.items():
            left = 0.5 ** (max(0.0, delta) / self.TICKED_PER_HOUR / hours)
            setattr(self, key, rest + (getattr(self, key) - rest) * left)
        self.calculate_all(needs, mbti)

    def to_dict(self) -> dict:
        return self.__dict__.copy()

    @staticmethod
    def _clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
        return max(lo, min(hi, value))

    def calculate_all(self, needs, mbti=None):
        """Derive behavioral-output drives from needs + personality.
        This is what makes personality affect *what Sarah wants to do*,
        not just how she phrases it (see agents/sarah_identity.md)."""
        if needs is None:
            return
        self.aggression = self.calculate_aggression(needs)
        self.retreat = self.calculate_retreat(needs)
        self.social = self.calculate_social(needs)
        self.rest = self.calculate_rest(needs)
        self.explore = self.calculate_explore(needs, mbti)
        self.focus = self.calculate_focus(needs)

    def calculate_aggression(self, needs) -> float:
        pos = self.stress * 0.003 + (1.0 - needs.sanity) * 0.005
        if needs.morale > 0.5:
            pos += (needs.morale - 0.5) * 0.4
        neg = self.anxiety * 0.004 + needs.pain * 0.002 + needs.fatigue * 0.003
        if needs.morale < 0.5:
            neg += (0.5 - needs.morale) * 0.3
        return self._clamp(pos - neg)

    def calculate_retreat(self, needs) -> float:
        pos = self.anxiety * 0.005 + needs.pain * 0.004 + self.stress * 0.002 + needs.corruption * 0.003
        neg = needs.sanity * 0.002
        if needs.morale < 0.5:
            pos += (0.5 - needs.morale) * 0.4
        if needs.morale > 0.5:
            neg += (needs.morale - 0.5) * 0.3
        return self._clamp(pos - neg)

    def calculate_social(self, needs) -> float:
        pos = needs.loneliness * 0.004 + needs.boredom * 0.003
        if needs.morale > 0.5:
            pos += (needs.morale - 0.5) * 0.2
        neg = self.anxiety * 0.003 + self.stress * 0.002 + needs.fatigue * 0.002 + (1.0 - needs.sanity) * 0.003
        return self._clamp(pos - neg)

    def calculate_rest(self, needs) -> float:
        pos = needs.fatigue * 0.15 + needs.hunger * 0.1 + needs.thirst * 0.1 + needs.pain * 0.1 + needs.exhaustion * 0.2
        pos += self.effort * 0.4
        neg = self.stress * 0.05 + needs.boredom * 0.1
        return self._clamp(pos - neg)

    def calculate_explore(self, needs, mbti=None) -> float:
        """Curiosity/exploration drive. `mbti.mind` (intuition) is Sarah's
        chaos-mind associative-thinking trait - the more intuitive she is,
        the more this drive pulls her toward investigating on her own."""
        pos = needs.boredom * 0.5 + (self.wonder - 0.5) * 0.4
        if mbti is not None:
            curiosity = (mbti.mind - 50) / 50.0
            if curiosity > 0:
                pos += curiosity * 0.15
        if needs.fatigue < 0.3:
            pos += (0.3 - needs.fatigue) * 0.15
        neg = self.anxiety * 0.15 + self.stress * 0.15 + needs.pain * 0.15
        if needs.fatigue > 0.5:
            neg += (needs.fatigue - 0.5) * 0.4
        return self._clamp(pos - neg)

    def calculate_focus(self, needs) -> float:
        pos = needs.sanity * 0.003
        if self.stress < 0.3:
            pos += (0.3 - self.stress) * 0.2
        neg = (1.0 - needs.sanity) * 0.004 + needs.fatigue * 0.003 + needs.pain * 0.002 + self.anxiety * 0.003
        if self.stress > 0.5:
            neg += (self.stress - 0.5) * 0.3
        return self._clamp(pos - neg)

    def get_summary(self, name: str = "") -> str:
        return (
            f"=== DRIVES FOR {name} ===\n"
            f"Aggression: {self.aggression:.2f}\n"
            f"Retreat:    {self.retreat:.2f}\n"
            f"Social:     {self.social:.2f}\n"
            f"Rest:       {self.rest:.2f}\n"
            f"Explore:    {self.explore:.2f}\n"
            f"Focus:      {self.focus:.2f}\n"
        )

class MBTIModule(DictAttrsMixin):
    def __init__(self):
        self.energy = 50
        self.mind = 50
        self.nature = 50
        self.tactics = 50
        self.identity = 50
        self.confidence = 1.0
        self.risk_tolerance = 0.5
        self.empathy = 0.5
        self.patience = 0.5

    def startup(self, existing_save: dict = {}):
        self.from_dict(existing_save)

    def to_dict(self) -> dict:
        return self.__dict__.copy()

class EnneagramModule:
    def __init__(self):
        self.type = "NONE"
        self.values = {}

    def startup(self, is_generated: bool, existing_save: dict = {}):
        self.from_dict(existing_save)

    def to_dict(self) -> dict:
        return {"type": self.type, "values": self.values}

    def from_dict(self, saved: dict):
        if not isinstance(saved, dict):
            return
        if isinstance(saved.get("type"), str):
            self.type = saved["type"]
        if isinstance(saved.get("values"), dict):
            self.values = saved["values"]

# What has a value of its own; the other drives are worked out from these.
SETTABLE = {**dict.fromkeys(NeedsModule.TICK_RATES, "needs"), **dict.fromkeys(DrivesModule.TICK_RATES, "drives"),
            **dict.fromkeys(DrivesModule.RESTS, "drives")}


def _values(mind) -> dict:
    return {name: getattr(getattr(mind, part, None), name, None) for name, part in SETTABLE.items()}


@contextmanager
def noting(mental_state, why):
    """Remembers that `why` moved whatever changes inside."""
    moved = getattr(mental_state, "moved", None)
    before = None if moved is None else _values(mental_state)
    yield
    if before is None:
        return
    at = datetime.now().isoformat()
    for name, value in _values(mental_state).items():
        if value != before[name]:
            moved[name] = {"why": str(why), "at": at}


# What an event does to what moves her. Besides these only time moves them, back to where each rests.
EVENT_STEPS = {
    "confirmed": ({"competence": -0.05, "purpose": -0.05}, "an action that a check confirmed"),
    "contradicted": ({"competence": 0.1, "purpose": 0.05, "stress": 0.1}, "an action that a check contradicted"),
    "failed": ({"competence": 0.1, "purpose": 0.05, "stress": 0.1}, "an action that failed"),
    "answered": ({"competence": -0.02}, "a question of her own that ended on an answer"),
    "spent": ({"competence": 0.03}, "a question of her own that ended on its budget"),
    "trouble": ({"purpose": 0.1, "stress": 0.05}, "something she looks after that is not in order"),
    "in order": ({"purpose": -0.3}, "a look that found things in order"),
    "news": ({"wonder": 0.15}, "something she did not know yet"),
    "nothing new": ({"wonder": -0.15}, "a look that found nothing new"),
    "company": ({"social_need": -0.2, "loneliness": -0.2}, "you talked with her"),
    "remembered": ({"social_need": -0.1}, "thinking back on what you shared"),
    "worked": ({"effort": 0.05, "recreation": 0.02}, "a round of work"),
    "own time": ({"recreation": -0.2}, "some time on what she likes"),
    "a light round": ({"effort": -0.1}, "a quiet look around"),
}


def drive_event(mental_state, event: str) -> None:
    steps, why = EVENT_STEPS[event]
    with noting(mental_state, why):
        for name, step in steps.items():
            part = getattr(mental_state, SETTABLE[name], None)
            if hasattr(part, name):
                setattr(part, name, max(0.0, min(1.0, getattr(part, name) + step)))


class MentalState:
    def __init__(self):
        self.moved = {}
        self.corrected = 0
        self.character_id = "sarah"
        self.needs = NeedsModule()
        self.drives = DrivesModule()
        self.mbti = MBTIModule()
        self.enneagram = EnneagramModule()

    def startup(self, is_generated: bool, existing_save: dict = {}):
        self.needs.startup(existing_save.get("needs", {}))
        self.mbti.startup(existing_save.get("mbti", {}))
        self.enneagram.startup(is_generated, existing_save.get("enneagram", {}))
        self.drives.startup(existing_save.get("drives", {}), self.needs, self.mbti)
        self._load_record(existing_save)

    def _load_record(self, saved):
        if isinstance(saved.get("moved"), dict):
            self.moved.update(saved["moved"])
        if type(saved.get("corrected")) is int:
            self.corrected = max(self.corrected, saved["corrected"])
        self.take_corrections(saved)

    def take_corrections(self, saved):
        """The owner's `mood set`, once each, from the saved file."""
        rows = saved.get("corrections")
        for row in rows if isinstance(rows, list) else []:
            name, value, seq = (row.get(k) for k in ("name", "value", "seq")) if isinstance(row, dict) else (None,) * 3
            if not isinstance(name, str) or name not in SETTABLE or type(seq) is not int or seq <= self.corrected \
                    or not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0:
                continue
            setattr(getattr(self, SETTABLE[name]), name, float(value))
            self.moved[name] = {"why": "set by you", "at": row.get("at")}
            self.corrected = seq
            self.drives.calculate_all(self.needs, self.mbti)

    def tick(self, delta: float):
        self.needs.tick(delta)
        self.drives.tick(delta, self.needs, self.mbti)

    def to_dict(self) -> dict:
        return {
            "needs": self.needs.to_dict(),
            "drives": self.drives.to_dict(),
            "mbti": self.mbti.to_dict(),
            "enneagram": self.enneagram.to_dict(),
            **({"moved": dict(self.moved)} if self.moved else {}),
            **({"corrected": self.corrected} if self.corrected else {}),
        }

    def from_dict(self, saved: dict):
        if not saved: return
        self.needs.from_dict(saved.get("needs", {}))
        self.drives.from_dict(saved.get("drives", {}))
        self.mbti.from_dict(saved.get("mbti", {}))
        self.enneagram.from_dict(saved.get("enneagram", {}))
        self._load_record(saved)

    def get_summary(self) -> str:
        """A plain-text summary of the character's actual digital state -
        physical needs plus the behavioral drives/personality that steer what
        it wants to do. Replaces the legacy RPG health/mana/stamina readout in
        the agent's world state (see modules/context.py)."""
        n, d, p = self.needs, self.drives, self.personality()
        lines = [
            f"Focus: {d.focus:.2f}   Explore: {d.explore:.2f}",
            f"Rest: {d.rest:.2f}   Social: {d.social:.2f}   Retreat: {d.retreat:.2f}",
            f"Stress: {d.stress:.2f}   Anxiety: {d.anxiety:.2f}   Aggression: {d.aggression:.2f}",
            f"Hunger: {n.hunger:.2f}   Thirst: {n.thirst:.2f}   Fatigue: {n.fatigue:.2f}",
            f"Sanity: {n.sanity:.2f}   Morale: {n.morale:.2f}   Boredom: {n.boredom:.2f}   Loneliness: {n.loneliness:.2f}",
        ]
        if p is not None:
            lines.append(
                f"Personality: E{p.energy:.0f} N{p.mind:.0f} F{p.nature:.0f} P{p.tactics:.0f} "
                f"(confidence {self.confidence():.2f}, risk tolerance {p.risk_tolerance:.2f})"
            )
        return "\n".join(lines)

    def confidence(self) -> float:
        """From her checked outcomes; mbti.confidence is the temperament, kept as it was."""
        from modules.soul.experience import lessons  # reaches the tool layer
        return lessons.confidence(self.character_id)

    def personality(self):
        """Return the MBTI module if it holds real baseline values (not the
        fresh all-50s defaults), else None. Used to omit a meaningless
        placeholder personality line from get_summary()."""
        mbti = getattr(self, "mbti", None)
        if mbti is None:
            return None
        # The default constructor sets every axis to 50; only treat it as a
        # real personality once values diverge (SetupPersonality() does this).
        if mbti.energy == 50 and mbti.mind == 50 and mbti.nature == 50 and mbti.tactics == 50:
            return None
        return mbti
