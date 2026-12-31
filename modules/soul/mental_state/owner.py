"""Her mood in words, and the owner's correction of it (SOUL-09).

Only the command line calls this; no model tool reaches it. A correction is written into the
saved mood and left there as a request, so that a running daemon takes it over at its next
save instead of writing the old value back. Then the value drifts and moves as before."""
from datetime import datetime
import json

from modules import audit_log
from modules.memory.json_file_store import locked_json, write_json_atomic
from modules.soul import persistence
from modules.soul.experience import lessons
from modules.soul.mental_state.mental_state import SETTABLE, MentalState
from modules.soul.reflection_log.reflection_log import (
    ENTRY_CORRECTION, SOURCE_OPERATOR, get_reflection_log_store)

LEVELS = ((0.2, "very low"), (0.4, "low"), (0.6, "middling"), (0.8, "high"))
PUSHES = ((-0.05, "against it"), (0.05, "neither way"), (0.3, "somewhat"))
STANDS_FOR = (("curiosity", "explore", "finding out what she does not know"),
              ("maintenance", "purpose", "keeping what she looks after in order"),
              ("competence", "competence", "doing things well"))


def _word(value, table, top) -> str:
    return next((word for limit, word in table if value < limit), top)


def _read(path) -> dict:
    """ValueError when the file cannot be used: it is then left as it is."""
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not all(isinstance(data.get(part, {}), dict)
                                             for part in ("needs", "drives", "moved")):
        raise ValueError("the saved mood is not readable")
    return data


def _moved(mind, name, rate) -> str:
    drift = "rises with time" if rate > 0 else "falls with time" if rate < 0 else "stays until something moves it"
    last = mind.moved.get(name)
    if not isinstance(last, dict):
        return drift
    return f"{drift}; last moved by: {last.get('why')} ({str(last.get('at'))[:19]})"


def _motives(drives) -> list:
    return ["motives:", *(f"  {motive} is her {name} drive ({getattr(drives, name):.2f}): {meaning}"
                          for motive, name, meaning in STANDS_FOR)]


def view(character) -> list:
    """Needs and drives in words, with what last moved them. Reads only."""
    mind = MentalState()
    mind.startup(False, _read(persistence._state_path(character)))
    lines = []
    for part, module in (("needs", mind.needs), ("drives", mind.drives)):
        lines.append(f"{part}:")
        for name, value in module.to_dict().items():
            if name in SETTABLE:
                rate = module.TICK_RATES[name]
                lines.append(f"  {name}: {_word(value, LEVELS, 'very high')} ({value:.2f}), "
                             f"{_moved(mind, name, rate)}")
            else:
                lines.append(f"  {name}: {_word(value, PUSHES, 'strongly')} ({value:.2f}), "
                             "worked out from needs and personality")
    return lines + _motives(mind.drives) + [lessons.confidence_words(character)]


def _write(path, data, name, value) -> float:
    part = SETTABLE[name]
    old = data.get(part, {}).get(name)
    old = old if isinstance(old, (int, float)) else getattr(getattr(MentalState(), part), name)
    rows = data.get("corrections")
    pending = [row for row in (rows if isinstance(rows, list) else [])
               if isinstance(row, dict) and type(row.get("seq")) is int]
    taken = data.get("corrected")
    seq = max([taken if type(taken) is int else 0, *(row["seq"] for row in pending)]) + 1
    at = datetime.now().isoformat()
    data.setdefault(part, {})[name] = value
    data["corrections"] = [*pending, {"seq": seq, "name": name, "value": value, "at": at}]
    data.setdefault("moved", {})[name] = {"why": "set by you", "at": at}
    write_json_atomic(path, data)
    return old


def set_value(character, name, value, reason) -> tuple:
    """(done, sentence)."""
    reason = reason.strip()
    if name not in SETTABLE:
        return False, f"Nothing was changed. Set one of: {', '.join(SETTABLE)}."
    if not 0.0 <= value <= 1.0:
        return False, f"Nothing was changed: {name} goes from 0 to 1."
    if not reason:
        return False, "Give a reason. Nothing was changed."
    with locked_json(persistence._state_path(character)) as path:
        old = _write(path, _read(path), name, value)
    audit_log.note("mood.changed", name, "set", "operator")
    content = f"The operator set her {name} from {old:.2f} to {value:.2f}: {reason}"
    noted = get_reflection_log_store(character).append(
        kind=ENTRY_CORRECTION, content=content, source=SOURCE_OPERATOR)
    missing = "" if noted > 0 else " The journal could not be written."
    return True, f"{name}: {old:.2f} -> {value:.2f}.{missing}"
