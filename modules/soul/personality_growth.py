"""What she has lived through shifts her personality a little, within hard limits.

A shift is added to the baseline SetupPersonality sets; the operator can see and undo every change."""
from contextlib import contextmanager
from datetime import datetime
import json
import logging
import math
import os
from pathlib import Path
import time

from modules import audit_log, operator_stop
from modules.memory.json_file_store import locked_json, state_dir, write_json_atomic

logger = logging.getLogger("PersonalityGrowth")

TRAITS = ("energy", "mind", "nature", "tactics", "identity")
STEP = 0.01
DAILY_LIMIT = 0.5
TOTAL_LIMIT = 5.0
HISTORY_LIMIT = 500
SHOWN_FROM = 0.1
_ONCE = "proposal:"
_warned = set()


def _warn_once(what, error):
    if what not in _warned:
        _warned.add(what)
        logger.warning("Personality growth: %s failed: %s: %s", what, type(error).__name__, error)


def path_of(character_id) -> Path:
    return Path(state_dir(character_id), "personality_growth.json")


def _fresh():
    return {"version": 1, "frozen": False, "shifts": {}, "history": []}


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _bounded(value):
    return max(-TOTAL_LIMIT, min(TOTAL_LIMIT, value))


def _entry_ok(row):
    return (isinstance(row, dict) and type(row.get("id")) is int and isinstance(row.get("at"), str)
            and row.get("trait") in (*TRAITS, None) and _number(row.get("delta"))
            and type(row.get("undone")) is bool
            and isinstance(row.get("why"), str) and isinstance(row.get("source"), str))


def shift_history(character_id) -> list:
    """The saved changes, read without setting an unreadable file aside."""
    try:
        data = json.loads(path_of(character_id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return _checked(data)["history"]


def _checked(data):
    if not (isinstance(data, dict) and data.get("version") == 1 and type(data.get("frozen")) is bool
            and isinstance(data.get("shifts"), dict) and isinstance(data.get("history"), list)):
        raise ValueError("unsupported or malformed personality growth file")
    return {"version": 1, "frozen": data["frozen"],
            "shifts": {trait: _bounded(value) for trait, value in data["shifts"].items()
                       if trait in TRAITS and (_number(value) or type(value) is int) and value},
            "history": [{**row, "delta": _bounded(row["delta"])}
                        for row in data["history"] if _entry_ok(row)][-HISTORY_LIMIT:]}


def _load(path):
    """Call under the lock. An unreadable file is kept aside and growth stays frozen, because
    the operator may have frozen it; OSError if that cannot be saved."""
    try:
        return _checked(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return _fresh()
    except (ValueError, RecursionError) as e:
        aside = f"{path}.unreadable-{time.strftime('%Y%m%dT%H%M%S')}"
        os.rename(path, aside)
        logger.warning("Personality growth file was unreadable (%s); kept it as %s. She is at her "
                       "baseline and growth is frozen", e, aside)
        data = {**_fresh(), "frozen": True}
        _record(data, datetime.now().astimezone().isoformat(timespec="seconds"), None, 0.0,
                "The file was unreadable: back to baseline and frozen until you unfreeze it.", "damage")
        write_json_atomic(path, data)
        return data


def read(character_id) -> dict:
    path = path_of(character_id)
    if not os.path.lexists(path):
        return _fresh()
    with locked_json(path):
        return _load(path)


@contextmanager
def _edit(character_id):
    """Yields the latest state under its lock and writes it only if it was changed."""
    with locked_json(path_of(character_id)) as path:
        data = _load(path)
        before = json.dumps(data)
        yield data
        if json.dumps(data) != before:
            write_json_atomic(path, data)


def shifts(character_id) -> dict:
    """The non-zero shifts; none when they cannot be read."""
    try:
        return {trait: value for trait, value in read(character_id)["shifts"].items() if value}
    except (OSError, ValueError) as e:
        _warn_once("reading", e)
        return {}


def _day(at):
    try:
        return datetime.fromisoformat(at).astimezone().date()
    except (ValueError, OverflowError, OSError):
        return None


def _delta(data, trait, sign, today):
    """How far this experience may move the trait now."""
    shift = data["shifts"].get(trait, 0.0)
    step = STEP * (1 - abs(shift) / TOTAL_LIMIT) if shift * sign > 0 else STEP
    used = sum(abs(row["delta"]) for row in data["history"]
               if row["trait"] == trait and _day(row["at"]) == today)
    size = min(step, DAILY_LIMIT - used)
    if size < 1e-6:
        return 0.0
    return round(_bounded(shift + sign * size) - shift, 6)


def _record(data, at, trait, delta, why, source):
    number = max((row["id"] for row in data["history"]), default=0) + 1
    data["history"] = [*data["history"], {
        "id": number, "at": at, "trait": trait, "delta": delta, "why": why, "source": source,
        "undone": False}][-HISTORY_LIMIT:]


def _move(data, trait, amount):
    data["shifts"][trait] = round(_bounded(data["shifts"].get(trait, 0.0) + amount), 6)


def _apply_experience(data, traits, why, source, now):
    if data["frozen"] or (source.startswith(_ONCE)
                          and any(row["source"] == source for row in data["history"])):
        return
    for trait, sign in traits.items():
        if trait not in TRAITS or sign not in (1, -1):
            continue
        delta = _delta(data, trait, sign, now.date())
        if delta:
            _move(data, trait, delta)
            _record(data, now.isoformat(timespec="seconds"), trait, delta, why[:200], source)


def experience(character_id, traits, why, source, now: datetime = None) -> None:
    """One lived experience, {trait: +1 or -1}. Never raises."""
    try:
        if operator_stop.is_stopped():
            return
        with _edit(character_id) as data:
            _apply_experience(data, traits, why, source, (now or datetime.now()).astimezone())
    except Exception as e:  # noqa: BLE001 - growth must never break what she was doing
        _warn_once("recording an experience", e)


def _undo_row(data, number) -> str | None:
    for row in reversed(data["history"]):
        if row["trait"] is None and row["id"] > number:
            return "that change was already cleared by a reset"
        if row["id"] == number and row["trait"] is not None:
            if row["undone"]:
                return "that change is already undone"
            _move(data, row["trait"], -row["delta"])
            row["undone"] = True
            return None
    return "there is no change with that id"


def undo(character_id, number) -> str | None:
    """Reverses one change once. Returns why not, or None when done."""
    with _edit(character_id) as data:
        refused = _undo_row(data, number)
    if refused is None:
        audit_log.note("personality.undo", "personality", f"change {number}", "operator")
    return refused


def set_frozen(character_id, frozen: bool) -> None:
    with _edit(character_id) as data:
        data["frozen"] = frozen
    audit_log.note("personality.frozen" if frozen else "personality.unfrozen", "personality", actor="operator")


def reset(character_id) -> None:
    with _edit(character_id) as data:
        data["shifts"] = {}
        _record(data, datetime.now().astimezone().isoformat(timespec="seconds"), None, 0.0,
                "Reset by the operator.", "operator")
    audit_log.note("personality.reset", "personality", actor="operator")


def summary(character_id) -> str:
    """One bounded line for her context, or nothing."""
    moved = shifts(character_id)
    parts = [f"{trait} {moved[trait]:+.1f}" for trait in TRAITS
             if abs(moved.get(trait, 0.0)) >= SHOWN_FROM]
    if not parts:
        return ""
    return f"Personality shift from your own experiences (out of 100): {', '.join(parts)}."


def apply(agent) -> None:
    """Baseline plus shift, to both copies of her personality. Never raises."""
    try:
        baseline = agent.personality_baseline
        moved = shifts(agent.character_id)
        if moved == agent.personality_shifts:
            return
        person, mbti = agent.personalityModule, agent.soul.mental_state.mbti
        for trait in TRAITS:
            value = baseline[trait]
            if trait in moved:
                value = max(0, min(100, value + moved[trait]))
            setattr(person, trait, value)
            setattr(mbti, trait, value)
        person.DeterminePersonalityType()
        person.CalculateDecisionWeights()
        mbti.confidence = person.decisionConfidence
        mbti.risk_tolerance = person.riskTolerance
        agent.personality_shifts = moved
    except Exception as e:  # noqa: BLE001 - the daemon's tick must survive this
        _warn_once("applying", e)
