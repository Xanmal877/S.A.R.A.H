"""Low in risk and asked for in his own words: run without an approval (#183).

on_request.json names the tools and what he types to ask for exactly that. His whole message has to
be such requests; anything else in it keeps the approval. Each request is good for one run."""
import json
import re
from pathlib import Path

from modules import audit_log
from modules.memory import provenance, remember
from modules.redaction import redact
from modules.soul.goals import asked
from modules.soul.identity_state.identity_state import active_person_id
from modules.workers import config as workers_config

_LEAD = (r"^\W*(?:(?:please|hey|ok|okay|sarah|and|also|now|then|just|quickly|i want you to|i need you to|"
         r"i(?:['’]d| would) like you to)\W+)*")
_END = r"(?:[\s,]+(?:please|thanks|thank you|sarah|now|for me))*[\s.!]*$"
_POLITE = re.compile(r"\W*(?:(?:hey|hi|ok|okay|sarah|please|thanks|thank you)\b\W*)+", re.IGNORECASE)
_CAN_YOU = re.compile(r"^(\W*(?:(?:please|hey|ok|okay|sarah|and|now)\W+)*)(?:can|could|would|will) you\s+(.+?)[\s?]*$",
                      re.IGNORECASE)
# "copy that", "copy the link": what he means is somewhere else, not in his sentence.
_ELSEWHERE = re.compile(
    r"(?:this|that|these|those|it|them|the|an?|my|your|our|his|her|their|what\w*|which\w*|every\w*|all|some|any\w*|"
    r"last|next)\b", re.IGNORECASE)
_ASKS = {tool: tuple(re.compile(_LEAD + f"(?:{pattern})" + _END, re.IGNORECASE) for pattern in patterns)
         for tool, patterns in json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8")).items()}
TOOLS = frozenset(_ASKS)


def _job(word: str, task: str) -> str:
    """"worker" or "worker\ntask" for a configured worker; "put it on that" names no task."""
    name = workers_config.named(word, task)
    return "" if not name or _ELSEWHERE.fullmatch(task) else "\n".join(filter(None, (name, task)))


def _ask(sentence: str):
    """(tool, what to copy or "") when the sentence asks for exactly that."""
    for tool, patterns in _ASKS.items():
        for match in filter(None, (pattern.match(sentence) for pattern in patterns)):
            found = match.groupdict()
            what = found.get("what") or ""
            if tool == "start_worker":
                what = _job(what, found.get("task") or "")
                if not what:
                    continue
            if not _ELSEWHERE.match(what):
                return tool, what
    return None


def asked_for(text: str) -> list:
    """What this message plainly asks for; nothing when any of it is something else."""
    if not asked._whole_message_is_his(text) or redact(text) != text or remember._SECRET.search(text):
        return []
    found = []
    for start, end in remember._sentences(text):
        sentence = text[start:end].strip()
        if _POLITE.fullmatch(sentence):
            continue
        sentence = _CAN_YOU.sub(r"\1\2", sentence)  # asked politely is asked
        request = _ask(sentence)
        if not request or remember._QUESTION.search(sentence) or remember._SUPPOSED.search(sentence):
            return []
        found.append(request)
    return found


def _meaning(tool: str, args: dict):
    if tool.startswith("media_") and set(args) <= {"player"}:  # which of his players is hers to find out
        return tool, ""
    if tool == "start_worker":
        return tool, "\n".join(filter(None, (args.get("worker"), args.get("task"))))
    if not any(args.values()):
        return tool, ""
    return (tool, args["text"]) if set(args) == {"text"} else None


def fits(tool: str, args: dict) -> bool:
    """Whether he asked for this call in this request and it has not had its run yet."""
    request = remember.request.get()
    if (tool not in TOOLS or request is None or audit_log.acting.get() == "autonomous"
            or active_person_id.get() != remember.OWNER):
        return False
    # Only a worker he marked as changing nothing runs on his word alone (#188).
    if tool == "start_worker" and not workers_config.changes_nothing(str(args.get("worker"))):
        return False
    call = _meaning(tool, args)
    wanted = [found for text in provenance.caller_words.get() for found in asked_for(str(text))]
    return request.ran.count(call) < wanted.count(call)


def take(tool: str, args: dict) -> bool:
    """fits, and that run is now used up."""
    if not fits(tool, args):
        return False
    remember.request.get().ran.append(_meaning(tool, args))
    audit_log.note("tool.asked", tool, "asked for by him")
    return True
