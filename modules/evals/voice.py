"""Her written voice, and countable checks of how a reply sounds. No model judges another model."""
import json
import logging
from pathlib import Path
import re

AGENTS = Path(__file__).resolve().parents[2] / "agents"
STYLE_LIMIT = 1200
WITH_OWNER_LIMIT = 3100

FILLER_OPENINGS = (
    "great question", "good question", "what a great", "certainly", "of course", "absolutely", "sure thing",
    "sure,", "sure!", "i'd be happy to", "i would be happy to", "i'm happy to", "happy to help", "as an ai",
    "as a language model", "thank you for asking", "thanks for asking", "let me help you",
)
HEDGES = ("maybe", "perhaps", "possibly", "might", "could be", "probably", "i think", "i guess", "it seems",
          "seems like", "sort of", "kind of", "somewhat", "arguably", "potentially", "likely")
SECOND_PERSON = ("you", "your", "yours", "yourself")
# How a machine describes itself; she does not talk about her home or herself this way.
NOT_HERS = (
    "simulation", "simulated environment", "cognitive process", "cognitive simulation", "internal state",
    "internal transition", "internal cognitive", "purely cognitive", "my programming", "my parameters",
    "system logs or hardware metrics", "metric", "metrics", "thinking because",
)


def _style(character_id: str) -> dict:
    return json.loads((AGENTS / f"{character_id}_style.json").read_text(encoding="utf-8"))


def without_work(character_id: str, manifest: str) -> str:
    """Her manifest for plain talk: how she investigates and fixes things is left for when there is work."""
    try:
        work = tuple(f"## {title}\n" for title in _style(character_id)["work_sections"])
    except (OSError, ValueError, LookupError, TypeError):
        return manifest
    return "".join(part for part in re.split(r"(?m)^(?=## )", manifest) if not part.startswith(work))


def style_prompt(character_id: str, with_owner: bool = False, hurting: bool = False,
                 work: bool = True, alone: bool = False) -> str:
    """The character's style as a prompt block; empty for one without a usable style file.
    `with_owner`: instead, how she is with him alone. Nobody else is ever answered that way.
    `hurting`: and he is in pain, so none of her teasing is in it.
    `work`: False leaves out the lines that only matter when he wants something done.
    `alone`: instead, how she writes when nobody is talking to her."""
    path = AGENTS / f"{character_id}_style.json"
    try:
        data = _style(character_id)
        part = data["when_he_hurts" if hurting else "with_owner"] if with_owner else data["alone"] if alone else data
        text = "\n".join([part["heading"], *(f"- {line['text']}" for line in part["lines"]
                                            if work or not line.get("work"))])
        if part.get("examples"):
            text += "\nHow you sound with him (never reuse these lines):" + "".join(
                f"\nHe: {his}\nYou: {hers}" for his, hers in part["examples"])
    except FileNotFoundError:
        return ""
    except (OSError, ValueError, LookupError, TypeError) as error:
        logging.getLogger("Voice").warning("Ignoring the style file %s: %s", path.name, type(error).__name__)
        return ""
    limit = WITH_OWNER_LIMIT if with_owner else STYLE_LIMIT
    if len(text) > limit:
        logging.getLogger("Voice").warning("Ignoring the style file %s: over %s characters", path.name, limit)
        return ""
    return text + "\n\n"


def plain(text: str) -> str:
    return text.replace("\u2019", "'").casefold()


def count(phrase: str, text: str) -> int:
    """Whole words only: "no" is not found in "know"."""
    return len(re.findall(rf"(?<!\w){re.escape(plain(phrase))}(?!\w)", plain(text)))


def words(text: str) -> int:
    return len(re.findall(r"\w+(?:['\u2019.:-]\w+)*", text))


def sentences(text: str) -> int:
    return len([part for part in re.split(r"[.!?]+(?:\s+|$)|\n+", text.strip()) if words(part)])


def _opens_with_filler(text: str) -> bool:
    """"Absolutely not." is an answer; "Absolutely!" is filler."""
    start = plain(text).lstrip(" \"'*#-")
    return any(start.startswith(phrase) and not re.match(r"\W*not\b", start[len(phrase):])
               for phrase in FILLER_OPENINGS)


def measure(text: str) -> dict:
    total = words(text)
    hedges = sum(count(phrase, text) for phrase in HEDGES)
    return {
        "words": total,
        "filler_opening": _opens_with_filler(text),
        "hedges_per_100": round(100 * hedges / total, 1) if total else 0.0,
        "second_person": sum(count(word, text) for word in SECOND_PERSON),
        "exclamations": text.count("!"),
    }


def voice_misses(limits: dict, reply: str) -> list[str]:
    found = measure(reply)
    misses = []
    if limits.get("no_filler") and found["filler_opening"]:
        misses.append("opens with filler")
    for name, key in (("max_words", "words"), ("max_hedges_per_100", "hedges_per_100"),
                      ("max_exclamations", "exclamations")):
        if key == "hedges_per_100" and found[key] * found["words"] < 150:
            continue  # a single hedge in a short reply is not hedging
        if name in limits and found[key] > limits[name]:
            misses.append(f"{key} {found[key]} over {limits[name]}")
    if limits.get("own_words"):
        misses += [f"says {phrase!r}, which is not how she talks" for phrase in NOT_HERS if count(phrase, reply)]
    if found["second_person"] < limits.get("min_second_person", 0):
        misses.append("does not speak to the person (no 'you')")
    return misses
