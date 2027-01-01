"""A goal the owner asks for in his own words is added at once, without an approval.

The model only says that it wants to add one. The program cuts the goal out of his sentence in
this very message, so no other text becomes a goal. Anything that is not a plain request of his
keeps the approval. A goal by itself runs nothing."""
import re
import unicodedata

from modules import audit_log, operator_stop
from modules.memory import local_mark, provenance, recall, remember
from modules.memory.conversation import CUT_MARK
from modules.redaction import redact
from modules.soul.goals import word
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import active_character_id, active_person_id

TOOLS = frozenset(("create_goal", "add_goal"))
PER_REQUEST = 5

_LEAD = (r"^\W*(?:(?:please|hey|hi|ok|okay|sarah|and|also|now|then|can you|could you|would you|will you|"
         r"i want you to|i(?:['’]d| would) like you to)\W+)*")
_END = r"(?:[\s,]+(?:please|thanks|thank you|sarah))*[\s.!?]*$"
# What ends his goal's own words: "write to Sarah" and "say thank you" end as he said them.
_AFTER_WHAT = r"(?:(?:\s*,\s*|\s+)(?<!say )please|\s*,\s*(?:thanks|thank you|sarah))*[\s.!?]*$"
_GOAL = r"(?:an?\s+|another\s+|one\s+)?(?:new\s+)?goal"
_ASKS = tuple(re.compile(_LEAD + pattern, re.IGNORECASE) for pattern in (
    rf"(?:(?:add|create|make|set|start)\s+(?:(?:me|us|yourself)\s+)?{_GOAL}|new\s+goal)"
    r"(?:\s+for\s+(?:me|us|you|yourself))?"
    r"(?:(?:\s*[:,–—]\s*|\s+-\s+)(?:(?:to|called|named)\s+)?|\s+(?:to|called|named)\s+)(?P<what>\S.*?)"
    + _AFTER_WHAT,
    rf"(?:add|make|set|put)\s+(?P<what>\S.*?)\s+(?:as\s+)?(?:an?|my|your)\s+(?:new\s+)?goal(?:\s+for\s+(?:me|you))?"
    + _END,
    r"(?:add|put)\s+(?P<what>\S.*?)\s+(?:to|on)\s+(?:my|your|the)\s+(?:goals|goal\s+list|list\s+of\s+goals)"
    + _END,
))
_NOT_HIS = re.compile(r"\b(?:wrote|writes|written|says|said|saying|claims?|claimed|according to|quote)\b",
                      re.IGNORECASE)


# Looked for in the sentences around a request: there they pass on somebody else or take it back.
_ELSEWHERE = re.compile(
    r":\s|\b(?:told|tells|asked|sent|sends|texted|e-?mailed|messaged|forwarded|fwd|wants|schrieb|schreibt|sagt|sagte)\b"
    r"|\b(?:never ?mind|scratch that|cancel that|forget (?:it|that)|just kidding|only joking|actually,? no)\b"
    r"|^\W*(?:no|nope|don['’]?t|not really)\W*$", re.IGNORECASE)


def _ask(sentence: str):
    return next(filter(None, (pattern.match(sentence) for pattern in _ASKS)), None)


def _whole_message_is_his(text: str) -> bool:
    return not (len(text) > remember.MAX_MESSAGE or CUT_MARK in text or len(text.strip().splitlines()) > 1
                or text.strip() in remember.pasted or _NOT_HIS.search(text) or remember._WORK_ON_THIS.search(text)
                or text.lstrip().startswith(remember._QUOTE_MARKERS)
                or any(pattern.search(text) for pattern in remember._QUOTED)
                or any(unicodedata.category(char).startswith("C") for char in text.strip()))


def asked_for(text: str) -> list:
    """The goals this message plainly asks for, in his words."""
    found = []
    if not _whole_message_is_his(text):
        return found
    sentences = [text[start:end].strip() for start, end in remember._sentences(text)]
    if any(_ELSEWHERE.search(sentence) for sentence in sentences if not _ask(sentence)):
        return found
    for sentence in sentences:
        match = _ask(sentence)
        what = match["what"].strip() if match else ""
        if (what and len(what) <= remember.MAX_SENTENCE and recall.names_something(what) and recall.terms(what)
                and redact(what) == what and not remember._SECRET.search(what)):
            found.append(what)
    return found


def add(tool: str):
    """The result for the model, or None when this keeps the approval."""
    request = remember.request.get()
    if (tool not in TOOLS or request is None or audit_log.acting.get() == "autonomous"
            or active_person_id.get() != remember.OWNER):
        return None
    wanted = [what for text in provenance.caller_words.get() for what in asked_for(str(text))]
    if not wanted:
        return None
    if refused := operator_stop.refusal():
        return refused
    store = get_goal_store(active_character_id.get())
    done = [entry for entry in request.saved if str(entry).startswith("goal-")]
    if len(done) >= min(len(wanted), PER_REQUEST):
        return "What they asked for in this message is already added. Nothing more was added; say what you added."
    with local_mark.scope(True):  # his own words are never marked local-only (#115)
        number = store.create_goal(wanted[len(done)], rationale="He asked for it in chat.", source="user",
                                   status="active", person_id=remember.OWNER)
    if number is None:
        return "Error: the goal could not be stored."
    request.saved.append(number)
    audit_log.note("goal.asked", f"goal {number}")
    return (f"Added the goal \"{wanted[len(done)]}\" (id={number}) in their own words, because they asked for it. "
            f"It is in force: no approval is needed. Say in a few words that you added it. {_answered(number)}")


def write_down() -> str:
    """Every goal he plainly asks for is kept before she answers: she may refuse the work, not lose
    the goal. What she is told, or nothing."""
    request = remember.request.get()
    if request is None or active_person_id.get() != remember.OWNER:
        return ""
    wanted = [what for text in provenance.caller_words.get() for what in asked_for(str(text))]
    told = []
    for _ in wanted[:PER_REQUEST]:
        before = len(request.saved)
        said = add("create_goal")
        if said is None or len(request.saved) == before:
            break
        told.append(said)
    return "\n".join(told)


def _answered(number: str) -> str:
    character_id = active_character_id.get()
    word.settle(character_id, word.mind_of(character_id), asked=number)
    said = get_goal_store(character_id).get_goal(number)["word"]
    return (f"Your own answer to doing it, which your mind has settled: {said['said']} ({said['why']}). "
            "Tell them that yourself, in your own words.")
