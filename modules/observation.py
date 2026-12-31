"""What she can say about the real time and machine (AUTO-04). Read when asked, never stored,
never written by a model. A reading that is missing or too old says "not known"."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import platform

import psutil

from modules import operator_stop
from modules.observationModule import _get_robotics_runtime

UNKNOWN = "not known"
VALUE_LIMIT = 80
_LINES = (("time", "[NOW] "), ("computer", "computer: "), ("body", "body: "),
          ("task", "task: "), ("actions", "possible: "))


@dataclass(frozen=True)
class Observation:
    what: str
    value: str | None
    source: str
    at: datetime
    fresh_for: float
    confidence: float = 1.0
    real: bool = True

    def text(self, now: datetime) -> str:
        if self.value is None or self.confidence <= 0 or now - self.at > timedelta(seconds=self.fresh_for):
            return UNKNOWN
        notes = [note for note, holds in (("simulated", not self.real),
                                          ("unconfirmed", self.confidence < 1)) if holds]
        value = " ".join(self.value.split())[:VALUE_LIMIT]
        return value + (f" ({', '.join(notes)})" if notes else "")


def _read(what, source, now, reader, fresh_for=60.0):
    try:
        value, confidence, real = reader()
    except Exception:  # noqa: BLE001 - an unreadable sensor is "not known", never a guess
        value, confidence, real = None, 0.0, True
    return Observation(what, value, source, now, fresh_for, confidence, real)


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
    get_runtime = _get_robotics_runtime()
    if get_runtime is None:
        return None, 0.0, True
    runtime = get_runtime(character_id)
    if runtime is None or not runtime.enabled:
        return "none", 1.0, True
    state, hardware = runtime.state, runtime.mode == "hardware"
    if state is None:
        return None, 0.0, hardware
    charge = "docked" if state.docked else "charging" if state.is_charging else "undocked"
    place = f"at {tuple(state.position)} facing {state.heading}"
    # Hardware state is the last acknowledged one and carries no time of its own.
    return f"{place}, battery {state.battery:.0f}%, {charge}", 0.5 if hardware else 1.0, hardware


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
        _read("computer", "psutil", now, _computer),
        _read("body", "robotics runtime", now, lambda: _body(character_id), fresh_for=10.0),
        _read("task", "agent", now, lambda: (task or "none", 1.0, True)),
        _read("actions", "operator stop and round kind", now, lambda: _actions(observe_only)),
    )


def lines(observations, now=None) -> str:
    """Four short lines at most: the task and what can be done share one."""
    now = now or datetime.now()
    found = {row.what: row for row in observations}
    said = [prefix + (found[what].text(now) if what in found else UNKNOWN) for what, prefix in _LINES]
    return "\n".join([*said[:3], "; ".join(said[3:])])
