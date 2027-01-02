"""Her line: which sentence of notebook.json says what a round holds, chosen by what happened and her mood."""
from datetime import date
import hashlib
import json
import logging
from pathlib import Path
import re

from modules.soul import bearing
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.word import ASKED

WORDS = json.loads(Path(__file__).with_name("notebook.json").read_text(encoding="utf-8"))
_CHECKS = ("surprised", "trouble", "step_passed")
logger = logging.getLogger("Notebook")


def worth_writing(group: str, answer: str) -> bool:
    """A check that found nothing wrong and nothing new that matters is counted, not thought."""
    if group == "surprised":
        return answer in WORDS["matters"]
    return group not in WORDS["quiet"]


def _tone(mind, group: str):
    drives = getattr(mind, "drives", None)
    felt = {row.get("feeling") for row in getattr(mind, "feelings", None) or [] if isinstance(row, dict)}
    if getattr(drives, "stress", 0.0) >= WORDS["cross_at"] or felt & {"annoyed", "hurt"}:
        return "cross"
    if getattr(drives, "effort", 0.0) >= WORDS["tired_at"]:
        return "tired"
    asked = group == "due" and hasattr(mind, "enneagram")
    return "cross" if asked and bearing.take(bearing._terms(mind), ASKED) == "reluctant" else None


def _pool(group: str, mind, recent: list) -> list:
    """Unused sentences: her mood's own first, then the group's, then plain ones for what was looked at."""
    spare = WORDS["spare"] if group in _CHECKS else []
    for pool in (WORDS.get(_tone(mind, group), {}).get(group, []), WORDS["say"][group], spare):
        if fresh := [sentence for sentence in pool if sentence not in recent]:
            return fresh
    return sorted(WORDS["say"][group], key=lambda s: recent[::-1].index(s) if s in recent else len(recent),
                  reverse=True)[:1]


def line(character_id: str, group: str, mind, seed: str = "", **slots) -> str:
    """One sentence with the round's own facts in it, none of the last 40 again."""
    try:
        with edit_state(character_id) as state:
            recent = state.get("notebook") if isinstance(state.get("notebook"), list) else []
            pool = _pool(group, mind, recent)
            mark = f"{character_id}|{date.today()}|{group}|{seed}|{sorted(slots.items())}|{len(recent)}"
            chosen = pool[int.from_bytes(hashlib.sha256(mark.encode()).digest()[:4]) % len(pool)]
            state["notebook"] = [*recent, chosen][-WORDS["recent"]:]
    except (OSError, ValueError) as e:
        logger.warning("Could not note the sentence: %s", e)
        chosen = WORDS["say"][group][0]
    text = chosen.format(**slots)
    if what := slots.get("what"):
        text = text.replace(f"{what}: {what} ", f"{what} ")
    # A unit's name keeps its small letter.
    text = re.sub(r"(^|[.!?] )([a-z])(?![\w-]*\.\w)", lambda m: m[1] + m[2].upper(), text)
    return text[:WORDS["limit"]]
