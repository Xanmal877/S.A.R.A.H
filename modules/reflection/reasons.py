"""Whether an unattended round has anything to be about (#129).

Read from stored state, never from a model. Kept beside the commitment state under "thinking"."""

from datetime import datetime, timedelta
import logging
import os
from typing import NamedTuple, Optional

from modules.context import bounded_text, contained
from modules.inbox import store as inbox
from modules.memory import conversation, local_mark, recall
from modules.memory.json_file_store import _read_json, state_dir
from modules.soul.goals import goal_selection, wants, word
from modules.soul.goals.commitment import MAX_ROUNDS_IN_A_ROW, edit_state, pot_empty, read_state
from modules.soul.goals.goals import UNATTENDED, get_goal_store
from modules.soul.reflection_log import reflection_log

logger = logging.getLogger("Reasons")

PERSON = "local:operator"
NOTHING = "nothing to think about"
FREE_GAP = timedelta(hours=4)
SAID_CHARS = 300
REST = timedelta(hours=6)
RECENT = 10
NAMED_AT_ONCE = 5
# Two thoughts say the same with the same content words, or with this many and this share of the shorter.
SAME_WORDS = 4
SAME_SHARE = 0.6
DAYS_KEPT = 60
REPEATED = "repeated"
SAVED = "saved"
_EVENTS = {"service-failed": "the service {} has newly failed",
           "disk-low": "space has newly run short on {}",
           "backup-failed": "{} has newly failed",
           "action-contradicted": "an approved action turned out to have no effect",
           "project-problem": "the project {} has something left broken or half done",
           "deadline-near": "a deadline is near and {} still has open work",
           "job-ended": "a job given to a worker has ended: {}"}


class Reason(NamedTuple):
    kind: str
    key: str
    text: str
    seen: tuple = ()  # the events and due items that stop being new once a round answered
    about: str = ""  # the goal of hers that is about the same event
    keys: tuple = ()  # the events or due items this one names


def _about(character_id: str, found: list, goal_id: str) -> list:
    """An event she already asks about is one thing with that question, not a second one."""
    goal = _readable("her goal", lambda: get_goal_store(character_id).get_goal(goal_id), None) or {}
    cause = goal.get("cause") or {}
    key = f"event|{cause.get('kind')}|{cause.get('subject')}"
    return [(row, reason._replace(about=goal_id) if reason.key == key else reason) for row, reason in found]


def _event_news(state: dict) -> dict:
    news = {}
    for key in _mapping(state.get("events")):
        kind, bar, subject = key.partition("|")
        if bar and kind in _EVENTS:
            news[f"event|{key}"] = _EVENTS[kind].format(contained(bounded_text(subject, 120)))
    return news


def _is_due(item: dict, now: datetime) -> bool:
    due, today = item.get("due"), now.date().isoformat()
    if item.get("state") != "open" or not due:
        return False
    return due < today or (due == today and item.get("at", "") <= now.strftime("%H:%M"))


def _due_news(items: list, now: datetime, local: bool) -> dict:
    news = {}
    for item in items:
        if _is_due(item, now):
            words = ("" if item.get(local_mark.FIELD) and not local
                     else f": {contained(bounded_text(item['text'], SAID_CHARS))}")
            key = f"due|{item['id']}|{item['due']}|{item.get('at', '')}|{now.date()}"
            news[key] = f"something on his list is due{words}"
    return news


def _readable(what: str, read, empty):
    try:
        return read()
    except (OSError, ValueError, KeyError, TypeError) as e:
        logger.warning("Could not look at %s: %s", what, type(e).__name__)
        return empty


def _said(character_id: str, since: float, local: bool) -> Optional[str]:
    """What he wrote to her since; only the words this model may read are quoted."""
    turns = conversation.recent_turns(character_id, PERSON)
    if not any(turn["at"] > since for turn in turns):
        return None
    shown = [turn for turn in conversation.recent_turns(character_id, PERSON, local_model=local)
             if turn["at"] > since and not turn.get(local_mark.FIELD)]
    if not shown:
        return "he said something to you"
    words, answer = (contained(bounded_text(" ".join(shown[-1][key].split()), SAID_CHARS)) for key in ("user", "reply"))
    return (f"he said to you: \"{words}\" and you answered: \"{answer}\". That is settled: do not answer it again "
            "or ask for it again; say only what is new because of it")


def _did(character_id: str, items: list, since: float) -> Optional[str]:
    after = datetime.fromtimestamp(since).isoformat()
    entries = reflection_log.get_reflection_log_store(character_id).list()
    if any(e.get("kind") != reflection_log.ENTRY_AUTONOMOUS and e.get("recorded_at", "") > after
           for e in entries):
        return "he decided on or corrected something of yours"
    if any(item.get("changed", "") > after and item["history"][-1]["by"] == "operator" for item in items):
        return "he changed something on his list"
    return None


def _spoke(character_id: str, items: list, heard, local: bool) -> Optional[Reason]:
    since = heard or 0.0
    said = _readable("the conversation", lambda: _said(character_id, since, local), None)
    did = said is None and bool(since) and _readable(
        "what he did", lambda: _did(character_id, items, since), None)
    text = said or did
    return Reason("said", f"said|{since}", f"since you last thought, {text}") if text else None


def goal_can_move(character_id: str, goal_dec: Optional[dict], state: dict = None,
                  now: datetime = None) -> bool:
    selected = (goal_dec or {}).get("selected")
    if not selected:
        return False
    resting = (state or read_state(character_id))["resting"]
    return resting.get(selected.get("goal_id", ""), "") <= (now or datetime.now()).isoformat()


def _goal(character_id: str, state: dict, goal_dec: Optional[dict], now: datetime) -> Optional[Reason]:
    if not goal_can_move(character_id, goal_dec, state, now):
        return None
    selected = goal_dec["selected"]
    whose = "one of your own" if selected.get("own") else "one he gave you"
    return Reason("goal", selected.get("goal_id", ""), f"a goal can move, {whose}: {selected['title']}")


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def _thinking(state: dict) -> dict:
    """Her round memory, only what has the right type: the file may have been edited."""
    saved = _mapping(state.get("thinking"))
    memory = {key: saved[key] for key in ("last", "heard", "mused") if type(saved.get(key)) in (int, float)}
    seen = saved.get("seen")
    memory["seen"] = [k for k in seen if isinstance(k, str)] if isinstance(seen, list) else []
    memory["resting"] = {k: v for k, v in _mapping(saved.get("resting")).items() if isinstance(v, str)}
    worked = _mapping(saved.get("worked"))
    if isinstance(worked.get("goal"), str) and type(worked.get("rounds")) is int:
        memory["worked"] = worked
    memory["days"] = {day: {k: n for k, n in counts.items() if type(n) is int}
                      for day, counts in _mapping(saved.get("days")).items() if isinstance(counts, dict)}
    return memory


def _remembered(state: dict) -> dict:
    """The same, to be changed and saved."""
    state["thinking"] = _thinking(state)
    return state["thinking"]


def decide(character_id: str, goal_dec: Optional[dict], local: bool, now: datetime = None) -> Optional[Reason]:
    """The reason that pulls hardest of those that hold and are not resting; None means no request."""
    now = now or datetime.now()
    state = read_state(character_id)
    memory = _thinking(state)
    items = _readable("his list", lambda: inbox.items(character_id, PERSON), [])
    events, due = _event_news(state), _due_news(items, now, local)
    present = {*events, *due}
    mind = _readable("her mood", lambda: word.mind_of(character_id), None)
    found = [*_news(memory, events, due, mind, now), *_other(character_id, state, memory, items, local, mind, now)]
    selected = (goal_dec or {}).get("selected") or {}
    if moving := _goal(character_id, state, goal_dec, now):
        parts = selected.get("parts") or {"a goal": wants.RULES["base"]["goal"]}
        weighed = wants.row(selected.get("kind", "hers"), moving.key, moving.text, parts, selected.get("must", False))
        found = [*_about(character_id, found, moving.key), (weighed, moving)]
    if pot_empty(character_id, now):  # the day's tool runs are spent: what needs none goes on
        found = [(row, reason) for row, reason in found if row["must"] or reason.kind in ("due", "said", "free")]
    top = wants.best([row for row, _ in found])
    reason = next((reason for row, reason in found if row is top), None)
    return reason and reason._replace(seen=reason.seen or tuple(set(memory["seen"]) & present))


def outpulls(character_id: str, row: dict, drives, mind, local: bool, now: datetime = None) -> bool:
    """Whether this pulls at least as hard as everything else that waits for a round."""
    now = now or datetime.now()
    state = read_state(character_id)
    memory = _thinking(state)
    items = _readable("his list", lambda: inbox.items(character_id, PERSON), [])
    others = [*_news(memory, _event_news(state), _due_news(items, now, local), mind, now),
              *_other(character_id, state, memory, items, local, mind, now)]
    goals = _readable("her goals", lambda: goal_selection.select_goal(
        character_id, drives=drives, mind=mind, person_id=UNATTENDED, worked=state.get("done"))["candidates"], [])
    rows = [*(found for found, _ in others), *({**g, "must": False} for g in goals
                                              if g["goal_id"] not in state["resting"])]
    top = wants.best(rows)
    return row["pull"] >= wants.RULES["threshold"] and (
        top is None or not top["must"] and row["pull"] >= top["pull"])


def _news(memory: dict, events: dict, due: dict, mind, now: datetime) -> list:
    """(row, reason) for what is new among what the runtime noticed and what is due on his list.
    A responsibility he configured is a row of its own that goes first."""
    seen, found = set(memory["seen"]), []
    resting = {k for k, until in memory["resting"].items() if until > now.isoformat()}
    urgent = {k: v for k, v in events.items() if wants.responsibility(*k.split("|")[1:])}
    others = {k: v for k, v in events.items() if k not in urgent}
    for kind, row_kind, news, must in (("event", "noticed", urgent, True), ("event", "noticed", others, False),
                                       ("due", "due", due, False)):
        fresh = sorted(k for k in news if k not in seen and k not in resting)[:NAMED_AT_ONCE]
        if fresh:
            # Only what the round is told about stops being new.
            text = "; ".join(news[k] for k in fresh)
            reason = Reason(kind, fresh[0], text, (*(seen & {*events, *due}), *fresh), keys=tuple(fresh))
            found.append((wants.thing(row_kind, fresh[0], text, mind, must), reason))
    return found


def _other(character_id: str, state: dict, memory: dict, items: list, local: bool, mind, now: datetime) -> list:
    """(row, reason) for what he said or did, and for a free thought."""
    found, last = [], memory.get("last")
    said = _spoke(character_id, items, memory.get("heard", last), local)
    if said:
        found.append((wants.thing("said", said.key, said.text, mind), said))
    rested = memory["resting"].get("free", "") <= now.isoformat()
    mused = memory.get("mused", last)  # looking at the machine is not time spent on her own life
    if rested and (mused is None or abs(now.timestamp() - mused) >= FREE_GAP.total_seconds()):
        free = Reason("free", "free", "it has been a long while: one free thought is yours")
        found.append((wants.thing("free", "free", free.text, mind), free))
    return found


def _worked(state: dict, memory: dict, goal_id: str, moved: bool, now: datetime) -> None:
    """A goal that had its rounds in a row without a step passing rests, also when it is the only one."""
    before = memory.get("worked") or {}
    rounds = 0 if moved else 1 + (before.get("rounds", 0) if before.get("goal") == goal_id else 0)
    if rounds >= MAX_ROUNDS_IN_A_ROW:
        state["resting"][goal_id], rounds = (now + REST).isoformat(), 0
    memory["worked"] = {"goal": goal_id, "rounds": rounds}


def thought(character_id: str, reason: Reason, now: datetime = None, *, goal_id: str = "",
            moved: bool = False) -> None:
    """A round answered: what it was about is no longer new."""
    now = now or datetime.now()
    with edit_state(character_id) as state:
        memory = _remembered(state)
        if goal_id:
            _worked(state, memory, goal_id, moved, now)
        at = now.timestamp()
        # A round about an event or a due item did not answer what he said meanwhile.
        news = reason.kind in ("event", "due")
        memory["heard"] = memory.get("heard", memory.get("last", 0.0)) if news else at
        memory["last"] = at
        if reason.kind == "free":
            memory["mused"] = at
        memory["seen"] = sorted(set(reason.seen))


def _same(first: set, second: set) -> bool:
    if first == second:
        return bool(first)
    shared = len(first & second)
    return shared >= SAME_WORDS and shared >= SAME_SHARE * min(len(first), len(second))


def said_before(character_id: str, text: str) -> bool:
    """Whether one of her last ten journaled thoughts already says this."""
    entries = _readable("the journal", lambda: reflection_log.get_reflection_log_store(character_id).list(), [])
    recent = [e for e in entries if e.get("kind") == reflection_log.ENTRY_AUTONOMOUS][:RECENT]
    words = set(recall.terms(text))
    return any(_same(words, set(recall.terms(e.get("content", "")))) for e in recent)


def rest(character_id: str, reason: Reason, now: datetime = None) -> None:
    """What led to a repeated thought is left alone for a while."""
    now = now or datetime.now()
    until = (now + REST).isoformat()
    with edit_state(character_id) as state:
        if reason.kind == "goal":
            state["resting"][reason.key] = until
            return
        memory = _remembered(state)
        kept = {k: v for k, v in memory["resting"].items() if v > now.isoformat()}
        memory["resting"] = {**kept, reason.key: until}


def note(character_id: str, name: str, now: datetime = None) -> None:
    """Count today's rounds by reason, the requests saved and the repeats."""
    day = (now or datetime.now()).date().isoformat()
    with edit_state(character_id) as state:
        days = _remembered(state)["days"]
        counts = days.setdefault(day, {})
        counts[name] = counts.get(name, 0) + 1
        for old in sorted(days)[:-DAYS_KEPT]:
            del days[old]


def tally(character_id: str, first, last) -> dict:
    """The counts between two dates, for the operator; reading writes nothing."""
    path = os.path.join(state_dir(character_id), "commitment.json")
    found = {}
    for day, counts in _thinking(_mapping(_read_json(path, {})))["days"].items():
        if first.isoformat() <= day <= last.isoformat():
            for name, count in counts.items():
                found[name] = found.get(name, 0) + count
    return found
