"""What she does with a round that is hers (#191): her code looks, compares, files and notes it. No model."""
import asyncio
import json
import logging
from typing import NamedTuple

from modules.memory import conversation, local_mark
from modules.redaction import redact
from modules.mind import found, means, musing, notes
from modules.reflection import reasons
from modules.soul.goals import answers, own_goals, step_rounds
from modules.soul.goals.commitment import edit_state, need_mark, read_state
from modules.soul.goals.goals import get_goal_store
from modules.web import curious, wonder

logger = logging.getLogger("Alone")
OPERATOR = "local:operator"
ABOUT_CHARS = 120
# The round reports what weighs most of what it looked at.
_ORDER = ("trouble", "surprised", "could_not", "same", "expected", "nothing", "looked")


class Want(NamedTuple):
    reason: object  # what `reasons` found, or None for a forced or plain goal round
    decision: dict  # the goal decision, or None


class Thought(NamedTuple):
    about: str = ""
    did: tuple = ()
    found: str = ""
    answer: str = ""
    line: str = None
    local: bool = True
    turned: dict = None  # a thought of her own: subject, source, take, consequence


class _Round:
    def __init__(self, agent, want: Want, hands):
        self.hands, self.reason, self.decision = hands, want.reason, want.decision or {}
        self.character_id = getattr(agent, "character_id", "sarah")
        self.mind = getattr(getattr(agent, "soul", None), "mental_state", None)

    def say(self, group: str, about: str, found: str = "", answer: str = "", **slots) -> Thought:
        about = " ".join(redact(about).split())[:ABOUT_CHARS]
        if found.startswith("it is "):
            found = f"{about} is {found[6:]}"
        line = None
        if notes.worth_writing(group, answer):
            line = notes.line(self.character_id, group, self.mind, about, **{"what": about, "found": found, **slots})
        return Thought(about, tuple(self.hands.tools_run), found, answer, line, self.hands.local)

    def known(self) -> dict:
        events = read_state(self.character_id).get("events")
        return means.known_names(self.character_id, events if isinstance(events, dict) else {})


def _marked(character_id: str, key: str, mark: list) -> list:
    """What was seen there last time; this one takes its place."""
    with edit_state(character_id) as state:
        marks = state.setdefault("marks", {})
        before = marks.pop(key, None)
        marks[key] = mark
        for old in list(marks)[:-50]:
            del marks[old]
    return before


def _phrase(reader: str, answer: str) -> str:
    return notes.WORDS["found"].get(reader, {}).get(answer, answer)


def _group(reader: str, answer: str, before, mark: list) -> str:
    words = notes.WORDS
    again = before is not None and mark == before
    if answer in words["bad"] or (answer == "new ones" and reader == "failed-services"):
        return "same" if again and answer != "new ones" else "trouble"
    if answer in words["unchanged"]:
        return "same"
    if answer == "new ones" or (before is not None and mark != before):
        return "surprised"
    if answer in ("none", "nothing", "nothing found"):
        return "same" if again else "nothing"
    return "same" if again else "expected"


async def _look(turn: _Round, tool: str, args: dict, cause: dict = None):
    """(group, phrase, answer, result) of one read-only call."""
    result = await turn.hands(tool, args)
    if result is None or str(result).startswith(("Error", "Refused")):
        return "could_not", notes.WORDS["found"]["refused"], "", result
    reader = means.RULES["reads"].get(tool)
    if reader is None:
        return "looked", notes.WORDS["found"]["looked"], "", result
    key = f"{tool} {json.dumps(args, sort_keys=True)}"
    previous = (read_state(turn.character_id).get("marks") or {}).get(key)
    found = answers.READERS[reader](result, previous or [], cause or {})
    if found is None:
        return "could_not", notes.WORDS["found"]["unreadable"], "", result
    answer, mark = found
    _marked(turn.character_id, key, mark)
    return _group(reader, answer, previous, mark), _phrase(reader, answer), answer, result


def _subject(tool: str, args: dict) -> str:
    named = args.get("service") or args.get("name")
    return named if named and named != "*" else notes.WORDS["subjects"].get(tool, tool.replace("_", " "))


async def _look_all(turn: _Round, calls: list, cause: dict = None):
    """The weightiest (group, about, phrase, answer) of several calls, and every (tool, args, result)."""
    seen, results = [], []
    for tool, args in calls:
        group, phrase, answer, result = await _look(turn, tool, args, cause)
        seen.append((group, _subject(tool, args), phrase, answer))
        results.append((tool, args, result))
    group, about, phrase, answer = min(seen, key=lambda row: _ORDER.index(row[0]))
    return ("expected" if group == "looked" else group, about, phrase, answer), results


def _stopped(tool: str, result, name: str):
    """The state of the named service or container that a remedy is for, or None."""
    if tool == "service_status":
        found = answers.service(result, [], {})
        return ("service", found[0]) if found else None
    rows = answers._container_rows(result) if tool == "list_containers" else None
    row = next((line for line in rows or [] if line.split()[-1:] == [name]), None)
    if row is None or " Up " in f" {row} ":
        return None
    return "container", "not running"


async def _remedy(turn: _Round, results: list, names: list, goal_id: str = None):
    """File the known cure once; the store refuses a second one and one he said no to."""
    for tool, args, result in results:
        for name in ([args["service"]] if tool == "service_status" else names):
            state = _stopped(tool, result, name) if result is not None else None
            rule = means.RULES["remedies"].get(state[0]) if state else None
            if not rule or state[1] not in rule["when"]:
                continue
            why = rule["why"].format(name=name, answer=state[1])
            filed = {"tool": rule["tool"], "args": json.dumps({rule["argument"]: name}), "rationale": why,
                     "evidence": f"{tool}: {state[1]}", **({"goal_id": goal_id} if goal_id else {})}
            said = str(await turn.hands("propose_action", filed))
            if said.startswith("Proposed") or "id=" in said and not said.startswith("Already"):
                action = rule["tool"].replace("_", " ")
                return turn.say("filed", f"{name} is {state[1]}; {action}", why, state[1])
    return None


def _template_calls(turn: _Round, template: dict, cause: dict) -> list:
    subject = cause.get("subject", "")
    *action, name = subject.split() or [""]
    calls = []
    for tool in template.get("tools", ()):
        if tool == "service_status":
            if action and action[0].endswith("_container"):
                continue
            calls.append((tool, {"service": name}))
        elif tool == "list_containers" and action and not action[0].endswith("_container"):
            continue
        elif tool == "project_status":
            calls.append((tool, {"name": subject}))
        elif tool == "retrieve_memory":
            calls.append((tool, {"key": _last_word(turn)}))
        else:
            calls.append((tool, {}))
    return calls


def _last_turn(turn: _Round) -> str:
    turns = conversation.recent_turns(turn.character_id, OPERATOR, local_model=turn.hands.local)
    shown = [t for t in turns if not t.get(local_mark.FIELD)]
    return shown[-1]["user"] if shown else ""


def _last_word(turn: _Round) -> str:
    words = means.recall.terms(_last_turn(turn))
    return words[0] if words else "today"


def _cause_names(cause: dict) -> list:
    return cause.get("subject", "").split()[-1:] if cause.get("kind") in ("service-failed",
                                                                         "action-contradicted") else []


async def _question(turn: _Round, goal: dict, template: dict) -> Thought:
    """Her own question: the template's tools, its answer list, and what she knew before."""
    cause = goal.get("cause") or {"kind": "drive"}
    subject = cause.get("subject", "")
    named = subject.split()[-1] if cause.get("kind") == "action-contradicted" else subject
    about = notes.WORDS["subjects"].get(template["id"]) or named or goal["title"]
    (group, _, phrase, answer), results = await _look_all(turn, _template_calls(turn, template, cause), cause)
    if filed := await _remedy(turn, results, _cause_names(cause), goal["goal_id"]):
        return filed
    thought = turn.say(group, about, phrase, answer)
    if thought.line or template["id"] in own_goals.MACHINE_TEMPLATES:
        return thought
    return await _free(turn)  # a question of hers that found nothing leaves her with her own life


async def _read_up(turn: _Round, goal: dict) -> Thought:
    """Something she likes: her own table words the query, the page's best sentence is what she keeps."""
    subject = goal["cause"]["subject"]
    sent = await asyncio.to_thread(curious.round, turn.character_id, turn.mind)
    if not sent:
        return turn.say("could_not", subject, "the web gave me nothing")
    turn.hands.tools_run.append("look_up")
    found = get_goal_store(turn.character_id).get_goal(goal["goal_id"])
    return turn.say("read", subject, sent, str(found.get("answer") or ""))


async def _step(turn: _Round, goal: dict, step: dict):
    """A step with a machine check is asked exactly that."""
    verdict = await step_rounds.check(turn.character_id, turn.decision, turn.hands.local)
    if turn.hands.guard:
        turn.hands.guard.check()
    turn.decision["verdict"] = verdict
    about = f"\"{goal['title']}\""
    if verdict is None:
        return turn.say("could_not", about, "its check may not be asked from here")
    _, passed, why = verdict
    return turn.say("step_passed" if passed else "step_failed", about, step["text"] if passed else why,
                    "passed" if passed else "failed")


def _unmatched(turn: _Round, goal: dict) -> Thought:
    with edit_state(turn.character_id) as state:
        needs = state.setdefault("needs", {})
        needs[goal["goal_id"]] = need_mark(goal, state)
        for old in list(needs)[:-100]:
            del needs[old]
    return turn.say("unmatched", f"\"{goal['title']}\"", "no tool of mine fits it")


async def _free_words(turn: _Round, goal: dict, text: str) -> Thought:
    known = turn.known()
    calls = means.find(text, known)
    if calls is None:
        return _unmatched(turn, goal)
    (group, about, phrase, answer), results = await _look_all(turn, calls)
    words = set(text.casefold().split())
    keep = words & set(means.RULES["keep"]) and not words & set(means.RULES["end"])
    names = [name for _, name in means.named(text, known)] if keep else []
    if filed := await _remedy(turn, results, names, goal["goal_id"]):
        return filed
    if goal.get("origin") != own_goals.SELF and answer:  # "" is a look she could not read anything from
        names = sorted({name for tool, _, result in results if tool == "list_failed_services"
                        for name in answers._SERVICE.findall(str(result))})[:3]
        phrase = f"{phrase}: {', '.join(names)}" if names else phrase
        if found.keep(turn.character_id, goal, phrase, turn.hands.read_local_only):
            return turn.say("for_him", goal["title"], phrase, answer)
    return turn.say(group, about, phrase, answer)


async def _goal(turn: _Round) -> Thought:
    selected = turn.decision["selected"]
    goal = get_goal_store(turn.character_id).get_goal(selected["goal_id"])
    if goal is None or (goal.get(local_mark.FIELD) and not turn.hands.local):
        return Thought(local=turn.hands.local)  # its words stay here: nothing to do or say
    if turn.hands.local and goal.get(local_mark.FIELD):
        turn.hands.read_local_only = True
    if goal.get("template") == own_goals.HOME_TEMPLATE["id"]:
        return await _free(turn)
    if goal.get("template") == wonder.TEMPLATE:
        return await _read_up(turn, goal)
    if template := own_goals.template_of(goal):
        if template["tools"]:
            return await _question(turn, goal, template)
    number = turn.decision.get("step")
    step = next((s for s in goal.get("steps") or [] if s["id"] == number), None)
    if step and step["check"] != "owner":
        return await _step(turn, goal, step)
    text = step["text"] if step else " ".join(
        str(goal.get(key) or "") for key in ("title", "next_action", "desired_outcome"))
    return await _free_words(turn, goal, text)


async def _event(turn: _Round) -> Thought:
    """What the computer just noticed: the template's tools, and the known cure filed."""
    told = None
    for key in turn.reason.keys or (turn.reason.key,):
        _, kind, subject = key.split("|", 2)
        template = own_goals.STARTING.get(kind)
        if template is None:
            continue
        cause = {"kind": kind, "subject": subject}
        (group, _, phrase, answer), results = await _look_all(turn, _template_calls(turn, template, cause), cause)
        if filed := await _remedy(turn, results, _cause_names(cause)):
            told = filed
        named = subject.split()[-1] if kind == "action-contradicted" else subject
        told = told or turn.say(group, named, phrase, answer)
    return told or Thought(local=turn.hands.local)


async def _due(turn: _Round) -> Thought:
    found = turn.reason.text.replace("something on his list is due", "something on your list is due")
    if calls := means.find(turn.reason.text.partition(": ")[2], turn.known()):
        await _look_all(turn, calls)
    return turn.say("due", "your list", found)


async def _said(turn: _Round) -> Thought:
    """Not answered again: only something she can check by rule follows from it."""
    words = _last_turn(turn) if "said to you" in turn.reason.text else ""
    calls = means.find(words, turn.known()) if words else None
    if not calls:
        return Thought("what he said", local=turn.hands.local)
    (group, about, phrase, answer), _ = await _look_all(turn, calls)
    return turn.say(group, about, phrase, answer)


async def _free(turn: _Round) -> Thought:
    """Something of her own life to turn over, or nothing."""
    with local_mark.scope(turn.hands.local) as scope:
        found = musing.muse(turn.character_id, turn.mind, turn.hands.local,
                            repeats=lambda text: reasons.said_before(turn.character_id, text))
        turn.hands.read_local_only = turn.hands.read_local_only or scope.marked
    if found is None:
        return Thought("nothing", local=turn.hands.local)
    return Thought(found.subject, tuple(turn.hands.tools_run), "", "", " ".join(redact(found.line).split()),
                   turn.hands.local, found.turned)


_BY_KIND = {"event": _event, "due": _due, "said": _said, "free": _free}


async def round(agent, want: Want, hands) -> Thought:  # noqa: A001 - the contract's name
    turn = _Round(agent, want, hands)
    selected = turn.decision.get("selected")
    kind = turn.reason.kind if turn.reason else "goal"
    if selected and (kind == "goal" or turn.reason.about == selected["goal_id"]):
        return await _goal(turn)
    return await _BY_KIND[kind](turn) if kind in _BY_KIND else Thought(local=hands.local)
