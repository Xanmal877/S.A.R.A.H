"""Her diary is written about her; in her head it is hers: third person into first, with first.json."""
import json
from pathlib import Path
import re

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_HERS = re.compile(r"\b(she|hers|her|herself)\b( +(\w+))?", re.IGNORECASE)


def _word(found) -> str:
    word, rest, after = found[1].lower(), found[2] or "", (found[3] or "").lower()
    if word == "she":
        mine = "I"
        if after in RULES["verbs"]:
            rest = f" {RULES['verbs'][after]}"
    elif word == "her":
        mine = "me" if not after or after in RULES["me_before"] else "my"
    else:
        mine = "mine" if word == "hers" else "myself"
    return (mine[0].upper() + mine[1:] if found[1][0].isupper() else mine) + rest


def person(text: str) -> str:
    return _HERS.sub(_word, re.sub(r"\bis she\b", "am I", str(text)))
