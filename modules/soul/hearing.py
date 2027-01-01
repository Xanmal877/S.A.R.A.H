"""Which remark about her, if any, the owner just made (#180).

Only a whole sentence of his own that matches a pattern of hearing.json is heard; no model is asked.
When in doubt nothing is heard, and one message holds at most one remark."""
import json
import logging
from pathlib import Path
import re

from modules.soul import bearing, feelings
from modules.soul.goals import asked
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID

logger = logging.getLogger("SoulHearing")

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


def _compile(pattern: str):
    whole = RULES["words"]["lead"] + "(?:" + pattern + ")" + RULES["words"]["tail"] + r"[\s.!?…]*"
    for name, piece in RULES["words"].items():
        whole = whole.replace("{" + name + "}", piece)
    return re.compile(whole, re.IGNORECASE)


_KINDS = {kind: tuple(map(_compile, patterns)) for kind, patterns in RULES["kinds"].items()}


def _kind(sentence: str) -> str | None:
    """Of the whole sentence, or of its parts when each of them is a remark."""
    if whole := _whole(sentence):
        return whole
    parts = [_whole(part) for part in re.split(r",\s+", sentence)]
    return next((kind for kind in _KINDS if kind in parts), None) if all(parts) else None


def _whole(sentence: str) -> str | None:
    asks = sentence.rstrip().endswith("?")
    return next((kind for kind, patterns in _KINDS.items()
                 if (not asks or kind in RULES["questions"])
                 and any(pattern.fullmatch(sentence) for pattern in patterns)), None)


def remark(text: str) -> str | None:
    text = str(text).strip()
    if not asked._whole_message_is_his(text):
        return None
    text = text.replace("’", "'")
    heard = {sentence: _kind(sentence) for sentence in _SENTENCE.split(text)}
    if any(asked._ELSEWHERE.search(sentence) for sentence, kind in heard.items() if not kind):
        return None
    return next((kind for kind in _KINDS if kind in heard.values()), None)


def hear(agent, person_id, text) -> None:
    """The one call, for an attended request: only the owner's own words leave anything."""
    mind = getattr(getattr(agent, "soul", None), "mental_state", None)
    if person_id != OWNER_PERSON_ID or mind is None or mind.personality() is None:
        return
    try:
        if heard := remark(text):
            take = bearing.take(bearing._terms(mind), heard) if heard in bearing.RULES["fits"] else None
            feelings.keep(mind, heard, take)
    except Exception as exc:  # noqa: BLE001 - a feeling must never stop a request
        logger.warning("Could not keep what was heard: %s", type(exc).__name__)
