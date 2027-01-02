"""What there is to turn over: one concrete thing each, with its facts, from her home, her records and him."""
from datetime import datetime
import json
from pathlib import Path
import re
from typing import NamedTuple

from modules.inbox.store import OPERATOR
from modules.memory import conversation, local_mark
from modules.memory.semantic_memory import get_semantic_store
from modules.mind import first
from modules.soul import feelings, pain
from modules.soul.goals import roots
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID
from modules.soul.person_profiles import get_person_profile_store

RULES = json.loads(Path(__file__).with_name("musing.json").read_text(encoding="utf-8"))
PART_CHARS = 90
RECENT = 60


class Subject(NamedTuple):
    source: str
    what: str  # the concrete thing
    slots: dict  # its facts, by name
    action: str = ""  # the home action it is about, when there is one
    went: bool = None  # how it came out
    places: tuple = ()  # the home objects it is about


class Look(NamedTuple):
    character: str
    mind: object
    local: bool
    now: datetime
    home: tuple  # (home, state), or None


def _first_part(text: str) -> str:
    """The first sentence of a diary line, in her own person; '' when it is too long to hold."""
    whole = first.person(text).strip()
    part = re.split(r"(?<=[.?!])\s+", whole)[0]
    part = part if len(part.split()) >= RULES["least_words"] else whole
    return part if len(part) <= PART_CHARS and len(part.split()) >= RULES["least_words"] else ""


def _rows(look: Look) -> list:
    return look.home[1]["history"][-RECENT:] if look.home else []


def _named(look: Look, action: str) -> str:
    """What she calls it: her word for an old thing, else the home's own `thing` for it."""
    offered = look.home[0]["actions"].get(action, {}) if look.home else {}
    return RULES["things"].get(action) or offered.get("thing", "")


def _thing(look: Look, row: dict) -> str:
    found = row["action"] == "build_clock" and re.search(RULES["project"], row["noticed"])
    return f"the {found[1]}" if found else _named(look, row["action"])


def _made(look: Look, action: str) -> bool:
    return action in RULES["made"] or "thing" in look.home[0]["actions"].get(action, {})


def made(look: Look) -> list:
    found, newest = [], {_thing(look, row): row for row in _rows(look) if _made(look, row["action"])}
    for row in newest.values():  # what she did there last; older goes are behind her
        came = _first_part(row.get("story") or row["noticed"])
        if came and _thing(look, row):
            found.append(Subject("made", _thing(look, row), {"found": came}, row["action"], row["succeeded"]))
    return found[::-1]


def book(look: Look) -> list:
    matches = (re.search(RULES["book"], first.person(row["noticed"])) for row in _rows(look)
               if row["action"] == "read_book")
    return [Subject("book", m["title"], {"found": m["idea"]}, "read_book") for m in matches if m][::-1]


def _short(part: str) -> str:
    """Of a book only its name: "I read Crows Who Count."."""
    book = re.search(r"book \d+ of \d+ from box \d+: ([^.?!]+[?!]?)", part)
    return f"I read {book[1]}." if book else part


def days(look: Look) -> list:
    if not look.home:
        return []
    start = look.home[0]["clock_start"]
    today = int((start + look.home[1]["world_seconds"]) // 86400)
    seen, found = {}, []
    for row in _rows(look):
        day = int((start + row["at"]) // 86400)
        part = _first_part(row["noticed"])
        before, went = seen.get((row["action"], day - 1), ("", None))
        differs = went != row["succeeded"] or re.findall(r"\d+", before) != re.findall(r"\d+", part)
        thing = _thing(look, row)
        if day == today and part and before and before != part and differs and thing:
            found.append(Subject("days", thing, {"before": _short(before), "found": _short(part)}, row["action"],
                                 row["succeeded"]))
        if part:
            seen[row["action"], day] = part, row["succeeded"]
    return found[::-1]


def _turns(look: Look) -> list:
    return local_mark.visible(conversation.recent_turns(look.character, OPERATOR, local_model=look.local))


def _known(look: Look) -> dict:
    """{known: what her rules have noted about how he is}, or nothing."""
    profile = get_person_profile_store(look.character).get_profile(OWNER_PERSON_ID) or {}
    notes = [row["note"] for row in local_mark.visible(profile.get("relationship_notes", []))
             if str(row.get("id", "")).startswith("rule-")]
    return {"known": notes[-1]} if notes else {}


def said(look: Look) -> list:
    """Something he told her; never pain, and nothing while he hurts."""
    if pain.still(look.character, OPERATOR, local_model=look.local):
        return []
    found = []
    for turn in _turns(look)[::-1]:
        words = re.sub(RULES["told"], "", " ".join(turn["user"].split()).strip(" .!"), flags=re.IGNORECASE)
        order = re.search(RULES["order"], words, re.IGNORECASE) or words.endswith("?")
        if not order and 2 < len(words.split()) and len(words) <= 60 and not pain.said(words):
            found.append(Subject("said", f"\"{words}\"", _known(look)))
    return found


def grudge(look: Look) -> list:
    words = feelings.words(look.mind) if hasattr(look.mind, "feelings") else ""
    return [Subject("grudge", words, {})] if words else []


def hour(look: Look) -> list:
    stamps = [datetime.fromtimestamp(turn["at"]) for turn in _turns(look)]
    days_then = {s.date() for s in stamps if s.hour == look.now.hour}
    if len(days_then) < 2 or look.now.date() in days_then:
        return []
    return [Subject("hour", f"{look.now.hour} o'clock", {"found": str(len(days_then))})]


def _obstacle(state: dict, project: str) -> str:
    """One whole sentence on what stands in the way."""
    if project == "workbench" and state["facts"].get("glue", {}).get("value") == "drying":
        kind = "glue"
    else:
        kind = "tired" if state.get("activity") and state["activity"]["action"] == "nap" else "mine"
    rows = RULES["obstacles"][kind]
    return rows[int(state["world_seconds"] // 3600) % len(rows)]


def _projects(home: dict) -> list:
    """(object, action, how far in words, field, of how many): the two old ones and what the home names."""
    old = [(name, action, far, "steps" if name == "workbench" else "read", RULES["steps"][name])
           for name, (action, far) in RULES["projects"].items()]
    return old + [(item["id"], *(item["project"][key] for key in ("action", "far", "field", "of")))
                  for item in home["objects"] if "project" in item]


def want(look: Look) -> list:
    """What she wants next at home, how far it is and what stands in the way."""
    if not look.home:
        return []
    home, state = look.home
    found = []
    for name, action, far, field, of in _projects(home):
        number = state["objects"].get(name, {}).get(field, 0)
        if 0 < number < of:
            slots = {"found": far.format(n=number), "way": _obstacle(state, name)}
            found.append(Subject("want", _named(look, action), slots, action))
    for goal in get_goal_store(look.character).list_active(limit=None):
        cause = goal.get("cause") or {}
        action = cause.get("subject")
        if cause.get("kind") == "home" and action in home["actions"]:
            slots = {"found": "", "way": _obstacle(state, "")}
            found.append(Subject("want", _named(look, action) or home["actions"][action]["label"], slots, action))
    return found


def _places(look: Look, actions) -> tuple:
    offered = look.home[0]["actions"] if look.home else {}
    return tuple(offered[action]["object"] for action in actions if action in offered)


def pair(look: Look) -> list:
    """Two things she keeps going back to that do not fit together."""
    if not look.home:
        return []
    tried = look.home[1]["tries"]
    return [Subject("pair", f"{_named(look, one)} and {_named(look, other)}", {"found": clash}, one,
                    places=_places(look, (one, other)))
            for one, other, clash in RULES["pairs"] if any(tried.get(one, [])) and any(tried.get(other, []))]


def lookup(look: Look) -> list:
    facts = get_semantic_store(look.character).retrieve(limit=RECENT)
    return [Subject("lookup", fact["key"][len("read up on "):], {"found": _first_part(str(fact["value"]))})
            for fact in local_mark.visible(facts) if str(fact.get("key", "")).startswith("read up on ")]


SOURCES = (made, book, days, said, grudge, hour, want, pair, lookup)


def all_of(character: str, mind, local: bool, now: datetime, log) -> list:
    look = Look(character, mind, local, now, roots._home_of(character))
    found = []
    for source in SOURCES:
        try:
            found += [subject if subject.places else subject._replace(places=_places(look, (subject.action,)))
                      for subject in source(look)]
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("Could not look back: %s", type(e).__name__)
    return found
