"""What she can say about the real time and machine (AUTO-04). Never stored on disk,
never written by a model. A reading that is missing or too old says "not known"."""
from dataclasses import dataclass
from datetime import datetime
import platform

import psutil

from modules import bodies, operator_stop
from modules.system import device

UNKNOWN = "not known"
VALUE_LIMIT = 100
_LINES = (("time", "[NOW] "), ("computer", "computer: "), ("body", "body: "),
          ("task", "task: "), ("actions", "possible: "))


@dataclass(frozen=True)
class Observation:
    what: str
    value: object  # a line, or the table check_machine answers with
    source: str
    at: datetime
    fresh_for: float
    confidence: float = 1.0
    real: bool = True
    facts: tuple = ()  # (name, value) pairs that are not in the prompt line

    def holds(self, now: datetime) -> bool:
        """Read and still fresh, so it may be said again."""
        return (self.value is not None and self.confidence > 0
                and 0 <= (now - self.at).total_seconds() <= self.fresh_for)

    def text(self, now: datetime) -> str:
        if self.value is None or self.confidence <= 0 or (now - self.at).total_seconds() > self.fresh_for:
            return UNKNOWN
        notes = [note for note, holds in (("simulated", not self.real),
                                          ("unconfirmed", self.confidence < 1)) if holds]
        value = " ".join(self.value.split())[:VALUE_LIMIT]
        return value + (f" ({', '.join(notes)})" if notes else "")


def _read(what, source, now, reader, fresh_for=60.0, facts=()):
    try:
        value, confidence, real = reader()
    except Exception:  # noqa: BLE001 - an unreadable sensor is "not known", never a guess
        value, confidence, real = None, 0.0, True
    return Observation(what, value, source, now, fresh_for, confidence, real, facts)


def _time(now):
    local = now.astimezone()
    offset = local.strftime("%z")
    return f"{local:%a %Y-%m-%d %H:%M} {local.tzname()} (UTC{offset[:3]}:{offset[3:]})", 1.0, True


def _computer():
    cpu = psutil.cpu_percent()  # 0.0 is what psutil answers before it has two samples
    load = f"{cpu:.0f}%" if cpu else UNKNOWN
    used = psutil.virtual_memory().percent
    return f"{platform.system()} {platform.machine()}, CPU {load}, memory {used:.0f}% used", 1.0, True


def _body(character_id):
    """From the registry of her bodies; one that runs but reports nothing is not known."""
    running = [body for body in bodies.registry.of(character_id) if body.holder is not None]
    robots = [body for body in running if body.kind == bodies.ROBOT]
    if any(not body.there() for body in robots):
        return None, 0.0, True
    said = bodies.registry.line(character_id)
    # Hardware state is the last acknowledged one and carries no time of its own.
    return said or "none", 0.5 if any(body.real for body in robots) else 1.0, all(body.real for body in robots)


def _actions(observe_only):
    if operator_stop.is_stopped():
        return "nothing, the operator stopped you", 1.0, True
    if observe_only:
        return "look and propose only", 1.0, True
    return "tools; risky ones need approval", 1.0, True


def observe(character_id, task=None, observe_only=False, now=None) -> tuple:
    now = now or datetime.now()
    return (
        _read("time", "system clock", now, lambda: _time(now)),
        _read("computer", "psutil, /sys and /proc", now, _computer, facts=device.facts()),
        _read("body", "registry of her bodies", now, lambda: _body(character_id), fresh_for=10.0),
        _read("task", "agent", now, lambda: (task or "none", 1.0, True)),
        _read("actions", "operator stop and round kind", now, lambda: _actions(observe_only)),
    )


def here(observations, now=None) -> str:
    """For plain talk: when it is and which body she has, not the state of the machine or a task."""
    now = now or datetime.now()
    found = {row.what: row for row in observations}
    return "\n".join(prefix + (found[what].text(now) if what in found else UNKNOWN)
                     for what, prefix in _LINES if what in ("time", "body"))


def lines(observations, now=None) -> str:
    """Four short lines at most: the task and what can be done share one."""
    now = now or datetime.now()
    found = {row.what: row for row in observations}
    said = [prefix + (found[what].text(now) if what in found else UNKNOWN) for what, prefix in _LINES]
    return "\n".join([*said[:3], "; ".join(said[3:])])
