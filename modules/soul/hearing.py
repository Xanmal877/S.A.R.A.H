"""Which remark about her, if any, the owner just made (#180).

Only a whole sentence of his own that matches a pattern of hearing.json is heard; no model is asked.
When in doubt nothing is heard, and one message holds at most one remark."""
import json
from pathlib import Path
import re

from modules.soul.goals import asked

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


def _compile(pattern: str):
    whole = RULES["words"]["lead"] + "(?:" + pattern + ")" + RULES["words"]["tail"] + r"[\s.!?…]*"
    for name, piece in RULES["words"].items():
        whole = whole.replace("{" + name + "}", piece)
    return re.compile(whole, re.IGNORECASE)


_KINDS = {kind: tuple(map(_compile, patterns)) for kind, patterns in RULES["kinds"].items()}


def _kind(sentence: str) -> str | None:
    asks = sentence.rstrip().endswith("?")
    return next((kind for kind, patterns in _KINDS.items()
                 if (not asks or kind in RULES["questions"])
                 and any(pattern.fullmatch(sentence) for pattern in patterns)), None)


def remark(text: str) -> str | None:
    text = str(text).replace("’", "'").strip()
    if not asked._whole_message_is_his(text):
        return None
    heard = {sentence: _kind(sentence) for sentence in _SENTENCE.split(text)}
    if any(asked._ELSEWHERE.search(sentence) for sentence, kind in heard.items() if not kind):
        return None
    return next((kind for kind in _KINDS if kind in heard.values()), None)
