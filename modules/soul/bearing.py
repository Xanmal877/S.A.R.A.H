"""Who she is, how she feels and how she takes what is said, in words, from her soul.

Her mind settles it by rule and the model only says it, as in Sakilera's Guide (#171). The same
soul in the same mood always takes the same remark the same way."""
import json
from pathlib import Path

from modules.soul import feelings

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
SOULS = Path(__file__).resolve().parents[2] / "agents"


def load_soul(character_id: str) -> dict:
    return json.loads((SOULS / f"{character_id}_soul.json").read_text(encoding="utf-8"))


def _terms(mind, now_felt=True) -> dict:
    mbti, drives = mind.mbti, mind.drives
    empathy, confidence = mbti.nature / 100, mbti.identity / 100
    terms = {"empathy": empathy, "selfish": 1 - empathy, "risk": (mbti.tactics + mbti.identity) / 200,
             "patience": 1 - mbti.tactics / 100, "confidence": confidence, "unshaken": 1 - confidence,
             "energy": mbti.energy / 100, "mind": mbti.mind / 100,
             **{name: float(value) for name, value in mind.enneagram.values.items()}}
    for trait, weights in RULES["weights"].items():
        value = sum(weight * terms.get(name, 0.0) for name, weight in weights.items())
        terms[trait] = max(0.0, min(1.0, 0.5 + (value - 0.5) * RULES["stretch"]))
    terms["wit"] = sum(weight * terms[name] for name, weight in RULES["wit"].items())
    terms["tired"] = max(0.0, drives.effort - 0.5)
    terms["anger"] = drives.stress
    for term, added in (feelings.felt(mind) if now_felt else {}).items():
        terms[term] = max(0.0, min(1.0, terms.get(term, 0.5) + added))
    return terms


def take(terms: dict, remark: str) -> str:
    def total(name, fit):
        return fit + sum(weight * (terms.get(term, 0.5 if term in RULES["centred"] else 0.0)
                                   - (0.5 if term in RULES["centred"] else 0.0))
                         for term, weight in RULES["pull"][name].items())
    fits = RULES["fits"][remark]
    return max(fits, key=lambda name: total(name, fits[name]))


def person(mind) -> str:
    terms = _terms(mind, now_felt=False)
    return ", ".join(words[terms[name] >= RULES["high"]] for name, words in RULES["person_words"].items()
                     if terms[name] >= RULES["high"] or terms[name] <= RULES["low"])


def mood(mind) -> str:
    felt = []
    for name, (low, high, below, above) in RULES["mood_words"].items():
        value = getattr(mind.drives, name)
        if value >= high:
            felt.append(above)
        elif low is not None and value <= low:
            felt.append(below)
    return ", ".join(filter(None, [*felt, feelings.words(mind)])) or "at ease"


def toward_him(mind) -> str:
    """How she takes each kind of remark now; empty for a character without a personality."""
    if mind.personality() is None:
        return ""
    terms, takes = _terms(mind), {}
    for remark in RULES["fits"]:
        takes.setdefault(take(terms, remark), []).append(remark)
    return ("How you take what he says now. Your own mind settled this; show it by the way you talk, never name it:\n"
            + "\n".join(f"- {', '.join(said)}: {RULES['take_words'][name]}" for name, said in takes.items())
            + "\n\n")
