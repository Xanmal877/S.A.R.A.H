"""What his words leave in her: a feeling that fades with real time (#180).

Rows are {feeling, v, at, times}, kept in mental_state.json. `times` is how often that feeling was
left on the day of `at`. His words are never kept."""
import json
import math
from pathlib import Path
import time

from modules.memory.json_file_store import locked_json, write_json_atomic
from modules.soul import persistence
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, active_person_id

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
AHEAD_S = 60.0  # a clock set back a little is not a row from the future


def _day(at: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(at))


def _number(value) -> bool:
    return type(value) in (int, float) and 0 <= value < math.inf


def _sound_row(row, now: float) -> bool:
    return (isinstance(row, dict) and row.keys() == {"feeling", "v", "at", "times"}
            and isinstance(row["feeling"], str) and row["feeling"] in RULES["strength"]
            and _number(row["v"]) and row["v"] <= RULES["cap"]
            and _number(row["at"]) and row["at"] <= now + AHEAD_S
            and type(row["times"]) is int and row["times"] >= 0)


def sound(rows, now: float | None = None) -> list:
    """The rows that can be believed, one per feeling and at most max_rows."""
    now = time.time() if now is None else now
    kept = {row["feeling"]: dict(row) for row in (rows if isinstance(rows, list) else []) if _sound_row(row, now)}
    return list(kept.values())[:RULES["max_rows"]]


def left(row: dict, now: float) -> float:
    value = row["v"] * 0.5 ** (max(0.0, now - row["at"]) / 3600 / RULES["half_life_h"])
    return value if value >= RULES["floor"] else 0.0


def _today(row: dict, now: float) -> int:
    return row["times"] if _day(row["at"]) == _day(now) else 0


def _lives(row: dict, now: float) -> bool:
    return bool(left(row, now) or _today(row, now))


def after(rows: list, remark: str, take: str, now: float) -> list:
    """The rows once she has taken this remark so: eased by an apology, else fed by the take."""
    held = {row["feeling"]: row for row in sound(rows, now) if _lives(row, now)}
    for feeling, share in RULES["eased_by"].get(remark, {}).items():
        if row := held.get(feeling):
            held[feeling] = {**row, "v": left(row, now) * share, "at": now, "times": _today(row, now)}
    if take in RULES["strength"]:
        row = held.get(take)
        times = _today(row, now) if row else 0
        gain = RULES["strength"][take] * RULES["repeat"] ** times
        value = min(RULES["cap"], (left(row, now) if row else 0.0) + gain)
        held[take] = {"feeling": take, "v": value, "at": now, "times": times + 1}
    return list(held.values())[-RULES["max_rows"]:]


def keep(mind, remark: str, take) -> None:
    """Writes what the remark leaves into her saved mood, and nothing else of it."""
    path = persistence._state_path(mind.character_id)
    with locked_json(path):
        try:
            with open(path, encoding="utf-8") as stream:
                saved = json.load(stream)
        except FileNotFoundError:
            saved = {}  # the life writes her needs and drives, never a talk
        if not isinstance(saved, dict) or mind.character_id in persistence._blocked:
            return
        before = saved.pop("feelings", [])
        rows = after(before, remark, take, time.time())
        mind.feelings = rows
        if rows != before:
            write_json_atomic(path, {**saved, **({"feelings": rows} if rows else {})})


def _of_him(mind) -> list:
    """Her feelings, or none where somebody else is being answered."""
    if active_person_id.get() not in (None, OWNER_PERSON_ID):
        return []
    return getattr(mind, "feelings", None) or []


def felt(mind, now: float | None = None) -> dict:
    """What the feelings add to the terms she takes a remark with."""
    now, added = time.time() if now is None else now, {}
    for row in sound(_of_him(mind), now):
        for term, weight in RULES["felt"][row["feeling"]].items():
            added[term] = added.get(term, 0.0) + weight * left(row, now)
    return added


def words(mind, now: float | None = None) -> str:
    """The strongest feeling in a few words, or ''."""
    now = time.time() if now is None else now
    strongest = max(sound(_of_him(mind), now), key=lambda row: left(row, now), default=None)
    if not strongest or left(strongest, now) < RULES["show"]:
        return ""
    return RULES["words"][strongest["feeling"]]
