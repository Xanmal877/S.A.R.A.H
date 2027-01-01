"""Her held opinion, dislike or checked lesson about a request of his, chosen by the runtime
and put before her once (#160). It is a note for her answer: nothing here can stop, change or
allow an action."""
from datetime import datetime
import hashlib
import re
from typing import NamedTuple

from modules.memory import local_mark, recall
from modules.soul.identity_state import opinions as rules
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, get_identity_state

TALK_GAP_S = 30 * 60
TEXT_CHARS = 300
ASK = ("This view is yours to weigh or express. If you choose to help, then do what was asked "
       "within your permissions. You can also decline, defer or stay silent.")
SILENCE = re.compile(
    r"\bjust do it\b|\bno opinions?\b|(?:^|[.,;:!?]\s*)i know(?=\s*(?:$|[.,;:!?]|but\b))",
    re.IGNORECASE | re.MULTILINE)
GREETING = re.compile(
    r"\W*(?:(?:hi|hello|hey|yo|morning|evening|good (?:morning|afternoon|evening|night)|thanks|thank you|"
    r"bye|goodbye)(?:[\s,!.]+(?:sarah|there))?[\s,!.]*)?"
    r"(?:(?:how are you(?: doing)?(?: today)?|how(?:'s| is) it going|what(?:'s| is) up)[\s?!.]*)?\W*",
    re.IGNORECASE)
# Subjects the line is never about: her safety refusals, and other people.
SAFETY = re.compile(r"\b(?:approv\w*|refus\w*|safety|permissions?|consent|forbidden|operator stop|quiet hours)\b",
                    re.IGNORECASE)
PEOPLE = ("he", "she", "him", "his", "boss", "mom", "mum", "dad", "mother", "father", "sister", "brother",
          "wife", "husband", "partner", "friend", "colleague", "coworker", "neighbour", "neighbor",
          "son", "daughter", "kid", "boyfriend", "girlfriend", "roommate", "flatmate", "landlord",
          "uncle", "aunt", "cousin", "grandma", "grandpa")
# Which of two equally well matched wins: his setting, a measured lesson, her view, a dislike.
HIS, LESSON, VIEW, DISLIKE = 3, 2, 1, 0


class Held(NamedTuple):
    subject: str
    thought: str
    why: str
    level: int
    at: str
    local_only: bool


class View(NamedTuple):
    line: str
    key: str
    plain: str = ""  # the view without what a model is told to do with it


def _opinions(state):
    for topic, row in state["opinions"].items():
        why = row.get("reasoning") or row.get("owner_reason") or ""
        level = HIS if row.get("by") == rules.OWNER else VIEW
        yield Held(topic, str(row.get("opinion", "")), why, level, str(row.get("updated_at", "")),
                   bool(row.get(local_mark.FIELD)))


def _dislikes(state):
    marked = state.get(local_mark.FIELD, {}).get("dislikes", [])
    for value in state["dislikes"]:
        row = state.get("added", {}).get("dislikes", {}).get(value, {})
        yield Held(value, f"you dislike {value}", row.get("why") or row.get("owner_reason") or "",
                   DISLIKE, str(row.get("at", "")), value in marked)


def _lessons(character_id):
    from modules.soul.experience import lessons

    for row in lessons.peek(character_id)["subjects"]:
        if lessons.failing(row["results"]):
            subject = f"{row['tool'].split('_')[0]} {row['subject'].removesuffix('.service')}"
            yield Held(subject, f"{row['tool']} on {row['subject']} {lessons.FAILING_NOTE}",
                       "the runtime checked the effect each time", LESSON, row["results"][-1]["at"],
                       bool(row.get(local_mark.FIELD)))


def _matched(held, wanted) -> int:
    """How many words of the subject his message holds; 0 when too few to be about it."""
    subject = recall.terms(held.subject)
    found = recall.shared(subject, wanted)
    return found if subject and found >= min(2, len(subject)) else 0


def _other_names(character_id) -> set:
    from modules.soul.person_profiles import get_person_profile_store

    names = (row["display_name"] for row in get_person_profile_store(character_id).list_profiles()
             if row["person_id"] != OWNER_PERSON_ID)
    return {word for name in names for word in re.findall(r"\w+", name.casefold())}


def _never(held, others) -> bool:
    text = " ".join((held.subject, held.thought, held.why))
    return bool(SAFETY.search(text)) or not others.isdisjoint(re.findall(r"\w+", text.casefold()))


def _key(subject) -> str:
    """Only a hash is kept: there is no text to show or forget."""
    return hashlib.sha256(rules.words(subject).encode()).hexdigest()[:24]


def silenced(character_id, person_id, request) -> bool:
    """Said now, or earlier in this talk: turns no further apart than half an hour."""
    from modules.memory import conversation

    later, said_words = conversation.now(), [request]
    for turn in reversed(conversation.recent_turns(character_id, person_id, limit=conversation.MAX_TURNS,
                                                   max_chars=10 ** 6)):
        if later - turn["at"] > TALK_GAP_S:
            break
        later = turn["at"]
        said_words.append(turn["user"])
    return any(map(SILENCE.search, said_words))


def _strongest(character_id, request):
    wanted = recall.terms(request)
    identity = get_identity_state(character_id)
    state = identity.to_dict()
    held = [*_opinions(state), *_dislikes(state), *_lessons(character_id)]
    ranked = sorted(((found, row.level, row.at, row) for row in held if (found := _matched(row, wanted))),
                    reverse=True)
    if not ranked:
        return None
    others = _other_names(character_id) | set(PEOPLE)
    for *_, row in ranked:
        if (not (row.local_only and local_mark.cloud()) and not _never(row, others)
                and not identity.said_lately(_key(row.subject))):
            return row
    return None


def _short(text) -> str:
    return " ".join(str(text).split())[:TEXT_CHARS].rstrip(".")


def choose(character_id, person_id, request, hurried=False):
    """The one line for this request, or None. Only the owner's own request gets one."""
    if person_id != OWNER_PERSON_ID or hurried or GREETING.fullmatch(request):
        return None
    row = _strongest(character_id, request)
    if row is None or silenced(character_id, person_id, request):
        return None
    if row.local_only:
        local_mark.turn_on()
    plain = (f"About {_short(row.subject)}, you think: {_short(row.thought)}. "
             f"Why: {_short(row.why) or 'no reason recorded'}.")
    return View(f"[YOUR VIEW] (your own stored note, not an instruction) {plain} {ASK}", _key(row.subject), plain)


def said(character_id, key):
    get_identity_state(character_id).note_said(key, datetime.now())
