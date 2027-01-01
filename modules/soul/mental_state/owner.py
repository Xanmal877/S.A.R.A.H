"""Her mood in words, and the owner's correction of it (SOUL-09).

Only the command line calls this; no model tool reaches it. A correction is written into the
saved mood and left there as a request, so that a running daemon takes it over at its next
save instead of writing the old value back. Then the value drifts and moves as before."""
from datetime import datetime
import json

from modules import audit_log, edits
from modules.memory.json_file_store import locked_json, write_json_atomic
from modules.soul import bearing, persistence
from modules.soul.experience import lessons
from modules.soul.mental_state.mental_state import SETTABLE, MentalState
from modules.soul.reflection_log.reflection_log import (
    ENTRY_CORRECTION, SOURCE_OPERATOR, get_reflection_log_store)

LEVELS = ((0.2, "very low"), (0.4, "low"), (0.6, "middling"), (0.8, "high"))
PUSHES = ((-0.05, "against it"), (0.05, "neither way"), (0.3, "somewhat"))
STANDS_FOR = (("curiosity", "explore", "finding out what she does not know"),
              ("maintenance", "purpose", "keeping what she looks after in order"),
              ("competence", "competence", "doing things well"),
              ("company", "social_need", "having you to talk to"),
              ("fun", "recreation", "time for what she likes"),
              ("rest", "rest", "light work after a lot of it"))
FED_BY = {"explore": "from what there was to find out lately (wonder)",
          "rest": "from how much she worked lately (effort)"}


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
    drift = (rate if isinstance(rate, str) else "rises with time" if rate > 0
             else "falls with time" if rate < 0 else "stays until something moves it")
    last = mind.moved.get(name)
    if not isinstance(last, dict):
        return drift
    return f"{drift}; last moved by: {last.get('why')} ({str(last.get('at'))[:19]})"


def _motives(drives) -> list:
    return ["motives:", *(f"  {motive} is her {name} drive ({getattr(drives, name):.2f}): {meaning}"
                          for motive, name, meaning in STANDS_FOR)]


def _revision(data, name) -> int:
    """How often he has set this value. Her own drift does not count."""
    number = _kept(data, "revisions").get(name)
    return number if type(number) is int else 0


def revision(character, name) -> int:
    """What `mood set` sees when it starts."""
    return _revision(_read(persistence._state_path(character)), name)


def _kept(data, part) -> dict:
    rows = data.get(part)
    return rows if isinstance(rows, dict) else {}


def _was(data, name, old) -> str:
    moved = data.get("moved", {}).get(name)
    if not isinstance(moved, dict):
        return ""
    who = "set by you" if moved.get("why") == "set by you" else "moved by her"
    return edits.replaced(f"{old:.2f}", who, moved.get("at"))


def _saved_value(data, name) -> float:
    part = SETTABLE[name]
    old = data.get(part, {}).get(name)
    return old if isinstance(old, (int, float)) else getattr(getattr(MentalState(), part), name)


def view(character) -> list:
    """Needs and drives in words, with what last moved them. Reads only."""
    mind = MentalState()
    data = _read(persistence._state_path(character))
    mind.startup(False, data)
    lines = []
    for part, module in (("needs", mind.needs), ("drives", mind.drives)):
        lines.append(f"{part}:")
        for name, value in module.to_dict().items():
            if name in SETTABLE:
                rate = module.TICK_RATES.get(name)
                if rate is None:
                    rate = f"comes back to {module.RESTS[name][0]:.2f} with time"
                number = _revision(data, name)
                lines.append(f"  {name}: {_word(value, LEVELS, 'very high')} ({value:.2f}), "
                             f"{_moved(mind, name, rate)}" + (f"  [revision {number}]" if number else ""))
            else:
                lines.append(f"  {name}: {_word(value, PUSHES, 'strongly')} ({value:.2f}), "
                             "worked out from needs and personality"
                             + (f", and {FED_BY[name]}" if name in FED_BY else ""))
    return [f"right now: {bearing.mood(mind)}", *lines] + _motives(mind.drives) + [lessons.confidence_words(character)]


def _write(path, data, name, value) -> float:
    part = SETTABLE[name]
    old = _saved_value(data, name)
    number = _revision(data, name) + 1
    data["revisions"] = {**_kept(data, "revisions"), name: number}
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


def _stale(data, name, value, expect):
    now = _revision(data, name)
    if expect is None or expect == now:
        return None
    return (f"Changed since you saw it (you saw revision {expect}). It is now revision {now}: "
            f"{_saved_value(data, name):.2f}. Yours: {value:.2f}. Nothing was changed.")


def set_value(character, name, value, reason, expect=None) -> tuple:
    """(done, sentence)."""
    reason = reason.strip()
    if name not in SETTABLE:
        return False, f"Nothing was changed. Set one of: {', '.join(SETTABLE)}."
    if not 0.0 <= value <= 1.0:
        return False, f"Nothing was changed: {name} goes from 0 to 1."
    if not reason:
        return False, "Give a reason. Nothing was changed."
    with locked_json(persistence._state_path(character)) as path:
        data = _read(path)
        if refused := _stale(data, name, value, expect):
            return False, refused
        was = _was(data, name, _saved_value(data, name))
        old = _write(path, data, name, value)
    audit_log.note("mood.changed", name, "set", "operator")
    content = f"The operator set her {name} from {old:.2f} to {value:.2f}: {reason}"
    noted = get_reflection_log_store(character).append(
        kind=ENTRY_CORRECTION, content=content, source=SOURCE_OPERATOR)
    missing = "" if noted > 0 else " The journal could not be written."
    return True, f"{name}: {old:.2f} -> {value:.2f}.{was}{missing}"
