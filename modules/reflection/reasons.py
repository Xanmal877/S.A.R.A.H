"""Whether an unattended round has a reason to ask a model at all (#129).

Read from stored state, never from a model. Kept beside the commitment state under "thinking"."""

from datetime import datetime, timedelta
import logging
import os
from typing import NamedTuple, Optional

from modules.context import bounded_text, contained
from modules.inbox import store as inbox
from modules.memory import conversation, local_mark, recall
from modules.memory.json_file_store import _read_json, state_dir
from modules.soul.goals.commitment import MAX_ROUNDS_IN_A_ROW, edit_state, read_state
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
           "action-contradicted": "an approved action turned out to have no effect"}


class Reason(NamedTuple):
    kind: str
    key: str
    text: str
    seen: tuple = ()  # the events and due items that stop being new once a round answered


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
    memory = {key: saved[key] for key in ("last", "heard") if type(saved.get(key)) in (int, float)}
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
    """The first reason that holds and is not resting; None means no request is made."""
    now = now or datetime.now()
    state = read_state(character_id)
    memory = _thinking(state)
    items = _readable("his list", lambda: inbox.items(character_id, PERSON), [])
    events, due = _event_news(state), _due_news(items, now, local)
    present = {*events, *due}
    seen = set(memory["seen"])
    resting = {k for k, until in memory["resting"].items() if until > now.isoformat()}
    for kind, news in (("event", events), ("due", due)):
        fresh = sorted(k for k in news if k not in seen and k not in resting)[:NAMED_AT_ONCE]
        if fresh:
            # Only what the round is told about stops being new.
            return Reason(kind, fresh[0], "; ".join(news[k] for k in fresh), (*(seen & present), *fresh))
    last = memory.get("last")
    heard = memory.get("heard", last)
    reason = _spoke(character_id, items, heard, local) or _goal(character_id, state, goal_dec, now)
    if reason is None and "free" not in resting and (
            last is None or abs(now.timestamp() - last) >= FREE_GAP.total_seconds()):
        reason = Reason("free", "free", "it has been a long while: one free thought is yours")
    return reason and reason._replace(seen=tuple(seen & present))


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
