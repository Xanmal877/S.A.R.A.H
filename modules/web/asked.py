"""The query in HIS sentence, cut out by rule (#186): no model words it. The patterns are in queries.json."""
import json
from pathlib import Path
import re

RULES = json.loads(Path(__file__).with_name("queries.json").read_text(encoding="utf-8"))
_ASKED = [re.compile(rf"^\W*{RULES['lead']}{pattern}$", re.IGNORECASE) for pattern in RULES["asked"]]
_ELSEWHERE, _HERE, _TRAILING = (re.compile(RULES[name], re.IGNORECASE) for name in ("elsewhere", "here", "trailing"))
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")


def _query(sentence: str):
    sentence = sentence.strip().rstrip(" .!?;")
    for pattern in _ASKED:
        if found := pattern.match(sentence):
            query = _TRAILING.sub("", found["query"]).strip(" ,:\"'")
            return None if not query or _ELSEWHERE.match(query) or _HERE.search(query) else query
    return None


def query_from(text: str):
    """What he asked her to look up, in his words; None when he asked for nothing of the kind.
    This only cuts it out: whether it may leave is decided when it is sent (leaves.refusal)."""
    return next(filter(None, map(_query, _SENTENCE.split(str(text)))), None)
