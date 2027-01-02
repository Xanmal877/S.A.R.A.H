"""Her likes, dislikes and opinions, by her own rules from her soul and experience. No model."""
from datetime import datetime
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import NamedTuple

from modules import operator_stop
from modules.inner_world import store
from modules.inner_world.home import load_home
from modules.memory import local_mark
from modules.soul import bearing
from modules.soul.identity_state import her_say, opinions
from modules.soul.identity_state.identity_state import get_identity_state

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
OWN = "her own"
TOPIC_WORDS, TOPIC_CHARS = 6, 80
UNKNOWN_LEAN = 0.12
EVEN = 0.05


class Taste(NamedTuple):
    like: float
    why: str
    known: bool


class Preferred(NamedTuple):
    topic: str
    why: str


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "sses", "xes")):
        return word[:-2]
    return word[:-1] if len(word) > 2 and word.endswith("s") and not word.endswith("ss") else word


def _words(text) -> tuple:
    return tuple(_stem(word) for word in re.findall(r"[\w']+", str(text).casefold()) if word not in RULES["stop"])


def _clamp(value: float) -> float:
    return round(max(-1.0, min(1.0, value)), 3)


def _number(topic, mind) -> int:
    """Stable for this topic and soul. Her enneagram, not her MBTI: that one grows."""
    soul = sorted((name, round(value, 2)) for name, value in mind.enneagram.values.items())
    return int.from_bytes(hashlib.sha256(json.dumps([_words(topic), soul]).encode()).digest()[:4], "big")


def _kind_of(words) -> dict | None:
    """The kind whose longest phrase the topic holds; the first of equals."""
    found = [(len(phrase), -order, kind) for order, kind in enumerate(RULES["kinds"])
             for phrase in map(_words, kind["words"]) if set(phrase) <= set(words)]
    return max(found, key=lambda row: row[:2])[2] if found else None


def _by_kind(topic, mind) -> Taste | None:
    kind = _kind_of(_words(topic))
    if kind is None:
        return None
    terms = bearing._terms(mind, now_felt=False)
    pulls = sum(weight * (terms.get(name, 0.5) - 0.5) for name, weight in kind["pull"].items())
    like = _clamp(kind["bias"] + RULES["stretch"] * pulls)
    return Taste(like, kind["like" if like >= 0 else "dislike"], True)


def _unknown(topic, mind) -> Taste:
    number = _number(topic, mind)
    lines = RULES["says"]["no_idea"]
    lean = (number % 1001 / 500 - 1) * UNKNOWN_LEAN
    return Taste(round(lean, 3), lines[number % len(lines)], False)


def _home_action(words) -> str | None:
    return next((action for action, names in RULES["home"].items()
                 if any(_words(name) == words for name in names)), None)


def _from_tries(tries) -> Taste:
    """She chose it each time herself: how often counts for it, how it went decides."""
    rate = sum(tries) / len(tries)
    like = _clamp((rate - 0.5) * 1.2 + len(tries) / 40)
    return Taste(like, RULES["says"]["lived_well" if like >= 0 else "lived_badly"], True)


def _tries(character, action) -> list:
    """How her last goes at it went, once there are enough to call it lived."""
    state = action and store.read_state(character, load_home())
    tries = state["tries"].get(action, []) if state else []
    return tries if len(tries) >= RULES["lived_times"] else []


def _lived(character, topic) -> Taste | None:
    tries = _tries(character, _home_action(_words(topic)))
    return _from_tries(tries) if tries else None


def _about_person(character, words) -> bool:
    names = (*her_say.PEOPLE, *RULES["people"], *her_say._other_names(character))
    people = {_stem(name) for name in names}
    return not people.isdisjoint(part for word in words for part in (word, word.split("'")[0]))


def _sign(text) -> int:
    """Which way a worded opinion goes; 0 when the words do not say."""
    words = f" {' '.join(_words(text))} "
    for name, sign in (("against", -1), ("for", 1)):
        if any(f" {' '.join(_words(said))} " in words for said in RULES[name]):
            return sign
    return 0


def _held_opinion(row, fallback: Taste) -> Taste:
    like = row.get("like")
    if type(like) not in (int, float):
        sign = _sign(row.get("opinion", ""))
        like = sign * max(abs(fallback.like), 0.5) if sign else fallback.like
    why = row.get("reasoning") or row.get("owner_reason") or row.get("opinion", "")
    return Taste(_clamp(like), str(why), True)


def _listed(state, words) -> Taste | None:
    for field, like, says in (("interests", 0.7, "liked"), ("dislikes", -0.7, "disliked")):
        for value in state[field]:
            if _words(value) == words:
                row = state.get("added", {}).get(field, {}).get(value, {})
                return Taste(like, row.get("why") or row.get("owner_reason") or RULES["says"][says], True)
    return None


def _topic_of(state, words) -> str | None:
    return next((topic for topic in state["opinions"] if _words(topic) == words), None)


def _hidden(state, words) -> bool:
    """A local-only record under a cloud model is neither told nor written over."""
    if not local_mark.cloud():
        return False
    topic = _topic_of(state, words)
    marked = state.get(local_mark.FIELD, {})
    return bool(topic and state["opinions"][topic].get(local_mark.FIELD)) or any(
        _words(value) == words for field in ("interests", "dislikes") for value in marked.get(field, []))


def _held(state, topic, mind) -> Taste | None:
    words = _words(topic)
    held = _topic_of(state, words)
    if held is None:
        return _listed(state, words)
    row = state["opinions"][held]
    if row.get(local_mark.FIELD):
        local_mark.turn_on()
    return _held_opinion(row, _by_kind(topic, mind) or _unknown(topic, mind))


def _verdict(like: float) -> str:
    return next(words for floor, words in RULES["verdicts"] if like > floor)


def _row(taste: Taste) -> dict:
    return {"opinion": _verdict(taste.like), "reasoning": taste.why, "updated_at": datetime.now().isoformat(),
            "kind": "taste", "basis": OWN, "like": taste.like, "start": taste.like}


def _add(state, topic, taste: Taste):
    """A new opinion of her own; what he removed does not come back by itself."""
    own = sum(row.get("basis") == OWN for row in state["opinions"].values())
    if (own < RULES["stored_topics"] and _topic_of(state, _words(topic)) is None
            and not opinions.was_removed(state, "opinion", topic)):
        state["opinions"][topic] = local_mark.mark(_row(taste))


def _name(topic) -> str:
    words = " ".join(str(topic).split()).casefold().strip(" .?!,")
    return re.sub(r"^(?:the|a|an) ", "", words)


def _her_own(state) -> dict:
    """Only what her rules made: no opinion or reason that came from somebody's words."""
    own = {topic: row for topic, row in state["opinions"].items()
           if row.get("basis") == OWN and row.get("by") != opinions.OWNER}
    return {**state, "opinions": own, "interests": [], "dislikes": []}


def of(character: str, topic: str, mind, guest: bool = False) -> Taste:
    """What she holds on it, else what she has lived, else what kind of thing it is.
    For a `guest` nothing of it is written down."""
    name = _name(topic)
    words = _words(name)
    if not words or len(words) > TOPIC_WORDS or len(name) > TOPIC_CHARS:
        return _unknown(name, mind)
    if _about_person(character, words):
        return Taste(0.0, RULES["says"]["person"], False)
    identity = get_identity_state(character)
    state = identity.to_dict()
    if _hidden(state, words):
        return _by_kind(name, mind) or _unknown(name, mind)
    held = _held(_her_own(state) if guest else state, name, mind)
    if held:
        return held
    taste = _lived(character, name) or _by_kind(name, mind)
    if taste is None:
        return _unknown(name, mind)
    if guest:
        return taste
    with identity._edit() as state:
        _add(state, name, taste)
    return taste


def lean(text: str, mind) -> float:
    """How that kind of thing sits with her, without keeping anything."""
    return (_by_kind(text, mind) or _unknown(text, mind)).like


def liking(character: str, topic: str, mind) -> float:
    """What she holds on it, else how that kind sits with her; nothing is written."""
    held = _held(get_identity_state(character).to_dict(), _name(topic), mind)
    return held.like if held else lean(topic, mind)


def form(character: str, topic: str, sign: int, why: str) -> bool:
    """A thought of hers makes an opinion or moves her own one a step; his and a removed one stay."""
    name = _name(topic)
    with get_identity_state(character)._edit() as state:
        held = _topic_of(state, _words(name))
        if held is None:
            _add(state, name, Taste(0.35 * sign, str(why)[:opinions.MAX_WHY], True))
            return _topic_of(state, _words(name)) is not None
        row = state["opinions"][held]
        if row.get("basis") != OWN or row.get("by") == opinions.OWNER:
            return False
        before = row["like"]
        _shift(row, 1.0 if sign > 0 else 0.0, datetime.now().date().isoformat())
        return row["like"] != before


def compare(character: str, topics: list, mind, guest: bool = False) -> Preferred:
    """The one she prefers of them, and why."""
    ranked = sorted(((of(character, topic, mind, guest), topic) for topic in topics),
                    key=lambda row: (row[0].like, row[0].known, _number(row[1], mind)), reverse=True)
    best, topic = ranked[0]
    if not any(taste.known for taste, _topic in ranked):
        return Preferred(topic, RULES["says"]["even"])
    if len(ranked) > 1 and best.like - ranked[1][0].like < EVEN:
        return Preferred(topic, RULES["says"]["either"])
    return Preferred(topic, best.why)


def _shift(row, worked: float, today: str):
    """One step toward how it went, within a day's and a lifetime's limit."""
    used = row.get("moved", 0.0) if row.get("day") == today else 0.0
    step = min(RULES["step"], RULES["day_limit"] - used)
    start = row.get("start", row["like"])
    low, high = start - RULES["total_limit"], start + RULES["total_limit"]
    like = _clamp(max(low, min(high, row["like"] + (step if worked > 0.5 else -step))))
    if step <= 1e-6 or like == row["like"]:
        return
    row.update(like=like, opinion=_verdict(like), day=today, moved=round(used + step, 3),
               updated_at=datetime.now().isoformat())


def _happened(character, action, now):
    names = RULES["home"].get(action)
    tries = _tries(character, action) if names else []
    if not tries or operator_stop.is_stopped():
        return
    taste = _from_tries(tries)
    with get_identity_state(character)._edit() as state:
        topic = next(filter(None, (_topic_of(state, _words(name)) for name in names)), None)
        row = state["opinions"].get(topic)
        if row is None:
            _add(state, _name(names[0]), taste)
        elif row.get("by") == opinions.OWNER:
            if _sign(row.get("opinion", "")) * taste.like < 0:  # his stays; hers waits beside it
                opinions.write(state, topic, _row(taste), None)
        elif row.get("basis") == OWN:
            _shift(row, tries[-1], now.date().isoformat())


def happened(character: str, action: str, now: datetime = None):
    """She did something at home, and her life is saved. Never raises: a taste must not stop it."""
    try:
        _happened(character, action, now or datetime.now())
    except (OSError, ValueError) as e:
        logging.getLogger("Taste").warning("What she lived was not kept: %s", e)
