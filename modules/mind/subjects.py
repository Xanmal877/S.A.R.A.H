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


def _thing(row: dict) -> str:
    found = row["action"] == "build_clock" and re.search(RULES["project"], row["noticed"])
    return f"the {found[1]}" if found else RULES["things"].get(row["action"], "")


def made(look: Look) -> list:
    found, newest = [], {_thing(row): row for row in _rows(look) if row["action"] in RULES["made"]}
    for row in newest.values():  # what she did there last; older goes are behind her
        came = _first_part(row.get("story") or row["noticed"])
        if came and _thing(row):
            found.append(Subject("made", _thing(row), {"found": came}, row["action"], row["succeeded"]))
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
        if day == today and part and before and before != part and differs and _thing(row):
            found.append(Subject("days", _thing(row), {"before": _short(before), "found": _short(part)}, row["action"],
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


def want(look: Look) -> list:
    """What she wants next at home, how far it is and what stands in the way."""
    if not look.home:
        return []
    home, state = look.home
    found = []
    for name, (action, far) in RULES["projects"].items():
        fields = state["objects"].get(name, {})
        number = fields.get("steps", fields.get("read", 0))
        if 0 < number < RULES["steps"][name]:
            slots = {"found": far.format(n=number), "way": _obstacle(state, name)}
            found.append(Subject("want", RULES["things"][action], slots, action))
    for goal in get_goal_store(look.character).list_active(limit=None):
        cause = goal.get("cause") or {}
        action = cause.get("subject")
        if cause.get("kind") == "home" and action in home["actions"]:
            slots = {"found": "", "way": _obstacle(state, "")}
            found.append(Subject("want", RULES["things"].get(action, home["actions"][action]["label"]),
                                 slots, action))
    return found


def pair(look: Look) -> list:
    """Two things she keeps going back to that do not fit together."""
    if not look.home:
        return []
    tried, things = look.home[1]["tries"], RULES["things"]
    return [Subject("pair", f"{things[one]} and {things[other]}", {"found": clash}, one)
            for one, other, clash in RULES["pairs"] if any(tried.get(one, [])) and any(tried.get(other, []))]


def lookup(look: Look) -> list:
    with local_mark.scope(look.local and not local_mark.cloud()):
        facts = get_semantic_store(look.character).retrieve(limit=RECENT, scope=set(), hypotheses=True)
    return [Subject('lookup', 'a web report', {'ref': f"f{fact['fact_id']}", 'local': fact.get(local_mark.FIELD)})
            for fact in facts if fact['person_id'] is None and fact['source_note'] == 'web'
            and fact['topic'].startswith('read up on ') and fact['source_kind'] == 'inferred'
            and fact['status'] == 'active' and 'hypothesis' not in fact and not fact.get('project')]


SOURCES = (made, book, days, said, grudge, hour, want, pair, lookup)


def all_of(character: str, mind, local: bool, now: datetime, log) -> list:
    look = Look(character, mind, local, now, roots._home_of(character))
    found = []
    for source in SOURCES:
        try:
            found += source(look)
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("Could not look back: %s", type(e).__name__)
    return found
