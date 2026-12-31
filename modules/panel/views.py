"""What the panel shows, read through the same stores and functions the command line uses.

A later feature is one reader and one row in SECTIONS; the page draws any section from this shape:
items of {key, title, hers, tag, fields: [(label, text, hers)], code, details, ref, actions}."""
import functools
import hashlib
import json
import re
from datetime import datetime

from modules.inner_world import store as inner_world_store
from modules.inner_world.config import inner_world_enabled
from modules.inner_world.home import load_home
from modules.inner_world.report import operator_view
from modules.llmClient import LLMClient
from modules.memory.semantic_memory import _person_label, get_semantic_store, source_kind_label
from modules.redaction import redact
from modules.soul import personality_growth
from modules.soul.action_proposals.action_proposals import PENDING_STATUSES
from modules.soul.experience import postconditions
from modules.soul.goals.commitment import is_overdue, read_state
from modules.soul.goals.goals import get_goal_store
from modules.soul.reflection_log.reflection_log import get_reflection_log_store

_VERBATIM = ("code", "args")  # exact arguments stay exact; they are already plain ASCII
_HER_KINDS = ("inferred", "generated")


def _when(iso) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):
        return str(iso or "unknown")


def _item(key, title, *, hers=False, tag="", fields=(), code="", details=(), ref="", actions=()) -> dict:
    return {"key": str(key), "title": str(title), "hers": hers, "tag": tag,
            "fields": [[label, str(text), who] for label, text, who in fields if text not in (None, "")],
            "code": code, "details": [str(line) for line in details], "ref": str(ref),
            "actions": list(actions)}


def _action(label, do, *, confirm="", ask="", danger=False, **args) -> dict:
    return {"label": label, "do": do, "args": args, "confirm": confirm, "ask": ask, "danger": danger}


def seen(entry: dict) -> str:
    """Changes when anything the owner decides on changes, so an old click is refused."""
    keys = ("id", "tool", "args", "status", "expires_at", "person_id", "goal_id", "rationale", "evidence")
    return hashlib.sha256(json.dumps([entry.get(k) for k in keys], sort_keys=True).encode()).hexdigest()


def _args(entry) -> str:
    return json.dumps(entry.get("args", {}), indent=2, sort_keys=True)


def _decision_actions(entry) -> list:
    tool, known = entry["tool"], {"id": entry["id"], "seen": seen(entry)}
    reject = _action("Reject", "proposal.reject", danger=True,
                     confirm=f"Reject this {tool} request? It can never run after that.", **known)
    if entry["status"] == "approved":
        return [_action("Run now", "proposal.run",
                        confirm=f"Run {tool} now, once, with exactly the arguments shown?", **known), reject]
    return [_action("Approve", "proposal.approve",
                    confirm=f"Approve {tool} with exactly the arguments shown? This does not run it.",
                    **known), reject]


def _proposal(entry, tag, actions=()) -> dict:
    return _item(entry["id"], f"She wants to use {entry['tool']}", tag=tag, ref=entry["id"],
                 code=_args(entry), actions=actions, fields=[
                     ("Her reason", entry.get("rationale"), True),
                     ("Her evidence", entry.get("evidence"), True),
                     ("For", entry.get("person_id"), False),
                     ("Risk", str(entry.get("risk_category") or "").replace("_", " "), False),
                     ("Expires", _when(entry.get("expires_at")), False)])


def _waiting(ctl, character) -> dict:
    store = ctl._store(character)
    items = [_proposal(e, "Interrupted: outcome unknown", ()) for e in store.list_interrupted()]
    for entry in store.list_pending(limit=200):
        tag = "Approved, not run yet" if entry["status"] == "approved" else "Waiting for your decision"
        items.append(_proposal(entry, tag, _decision_actions(entry)))
    note = ""
    if any(item["tag"].startswith("Interrupted") for item in items):
        note = ("Check what an interrupted action really did, then record it: "
                "sarah_ctl.py resolve <id> succeeded or failed.")
    return {"items": items, "note": note}


def _past(entry) -> dict:
    fields = [("Your note", entry.get("decision"), False),
              ("Result, from the tool", entry.get("outcome"), True)]
    if entry.get("outcome_recorded_at"):
        fields.append(("Effect", postconditions.verdict_line(entry.get("verification")), False))
    return _item(entry["id"], entry["tool"], tag=entry["status"].capitalize(), ref=entry["id"],
                 code=_args(entry), fields=[("Asked", _when(entry.get("created_at")), False), *fields])


def _decided(ctl, character) -> dict:
    entries = ctl._store(character).list(limit=200)
    return {"items": [_past(e) for e in entries if e["status"] not in PENDING_STATUSES][:8]}


def _model() -> str:
    return re.sub(r"(://)[^/\s@]+@", r"\1", LLMClient.from_node_config().describe_runtime())


def _now(ctl, character) -> dict:
    record = ctl.watchdog.heartbeat_snapshot(ctl.watchdog.DEFAULT_HEARTBEAT_PATH) or {}
    code, daemon, outcomes = ctl._daemon_status()
    current = read_state(character)["current"]
    goal = get_goal_store(character).get_goal(current) if current else None
    last = next((e for e in get_reflection_log_store(character).list() if e.get("kind") == "autonomous"), {})
    doing = [("Task", record.get("task") if code != 1 else None, True),
             ("Goal she is on", (goal or {}).get("title"), (goal or {}).get("origin") == "self"),
             ("Last reflection", last.get("content"), True),
             ("Reflected at", last and _when(last.get("recorded_at")), False)]
    if not any(text for _, text, _ in doing):
        doing = [("", "Nothing recorded yet.", False)]
    return {"items": [
        _item("doing", "Right now" if code != 1 else "Before she stopped running", fields=doing),
        _item("model", "Model", fields=[("", _model(), False)],
              details=["From the configuration. The model was not contacted."]),
        _item("screen", "Screen", fields=[("", ctl._screen_status(), False)]),
        _item("process", "Process", fields=[("", daemon, False)], details=[f"Last outcomes: {outcomes}"])]}


def _goal_actions(goal, focus) -> list:
    goal_id, actions = goal["goal_id"], []
    if goal_id != focus and not goal.get("person_id"):
        actions.append(_action("Focus", "goal.focus", id=goal_id))
    if goal.get("paused"):
        actions.append(_action("Resume", "goal.resume", id=goal_id))
    else:
        actions.append(_action("Pause", "goal.pause", id=goal_id))
    actions.append(_action("Drop", "goal.drop", ask="Why drop it?", danger=True, id=goal_id))
    return actions


def _goal(goal, focus) -> dict:
    hers = goal.get("origin") == "self"
    checkpoint = goal.get("checkpoint") or {}
    flags = [goal["status"].replace("_", " ").capitalize(),
             "paused" if goal.get("paused") else "", "focus" if goal["goal_id"] == focus else "",
             "overdue" if goal.get("deadline") and is_overdue(goal) else ""]
    return _item(goal["goal_id"], goal["title"], hers=hers, tag=", ".join(filter(None, flags)),
                 ref=goal["goal_id"], actions=_goal_actions(goal, focus), fields=[
                     ("Why", goal.get("rationale"), True),
                     ("Next step", goal.get("next_action"), True),
                     ("Blocked by", "; ".join(goal.get("blockers") or []), True),
                     ("Her inference", checkpoint.get("inference"), True),
                     ("Deadline", goal.get("deadline"), False),
                     ("Priority", f"{goal.get('priority', 3)} of 5", False),
                     ("Asked by", "her own idea" if hers else "someone else", False)])


def _goals(ctl, character) -> dict:
    goals = get_goal_store(character).list_active(limit=None)
    focus = read_state(character)["focus"]
    return {"items": [_goal(goal, focus) for goal in goals]}


def _home(ctl, character) -> dict:
    if not inner_world_enabled():
        return {"items": [], "empty": "Her simulated home is not enabled."}
    home = load_home()
    state = inner_world_store.read_state(character, home)
    if state is None:
        return {"items": [], "empty": "Enabled. She has not lived there yet.",
                "actions": [_action("Pause her world", "world.pause")]}
    lines = operator_view(home, state)
    toggle = (_action("Resume her world", "world.resume") if state["paused"]
              else _action("Pause her world", "world.pause"))
    return {"items": [_item("home", lines[0], fields=[("", line, True) for line in lines[1:3]],
                            details=lines[3:])],
            "actions": [toggle], "note": "Simulated. Nothing here happened to real things."}


@functools.lru_cache(maxsize=8)
def _baseline(ctl, character):
    return ctl._baseline(character)


def _change(row) -> dict:
    what = f"{row['trait']} {row['delta']:+.3f}" if row["trait"] else "all traits"
    actions = []
    if row["trait"] and not row["undone"]:
        actions.append(_action("Undo", "personality.undo", id=str(row["id"]),
                               confirm=f"Undo the change to {row['trait']}?"))
    return _item(f"change-{row['id']}", f"Changed {what}", tag="Undone" if row["undone"] else "",
                 ref=row["id"], actions=actions,
                 fields=[("Why", row["why"], True), ("When", _when(row["at"]), False)])


def _personality(ctl, character) -> dict:
    data = personality_growth.read(character)
    traits = [f"{trait}: {current:.2f} of 100 (baseline {base}, shift {shift:+.2f})"
              for trait, base, shift, current in ctl._trait_values(data, _baseline(ctl, character))]
    items = [_item("traits", "Traits", fields=[("", line, False) for line in traits])]
    items += [_change(row) for row in reversed(data["history"][-10:])]
    if data["frozen"]:
        return {"items": items, "note": "Frozen. To unfreeze: sarah_ctl.py personality unfreeze"}
    note = "" if data["history"] else "No changes yet."
    return {"items": items, "note": note, "actions": [_action(
        "Freeze personality", "personality.freeze",
        confirm="Freeze her personality? Unfreezing needs the command line.")]}


def _fact(character, fact) -> dict:
    person = fact.get("person_id")
    hers = fact.get("source_kind") in _HER_KINDS
    contradiction = fact.get("hypothesis")
    tag = "Open contradiction" if contradiction else "Unconfirmed" if fact["status"] == "hypothesis" else ""
    source = source_kind_label(fact.get("source_kind"))
    if fact.get("source_note"):
        source += f": {fact['source_note']}"
    return _item(f"fact-{fact['fact_id']}", fact["topic"], hers=hers, tag=tag, ref=fact["fact_id"], fields=[
        ("Remembered", fact["value"], hers),
        ("She also inferred", contradiction, True),
        ("Source", source, False),
        ("About", person and (_person_label(character, person) or person), False),
        ("Confidence", f"{fact['confidence']:.2f}", False)])


def _memory(ctl, character) -> dict:
    facts = get_semantic_store(character).retrieve(limit=100, max_limit=100, hypotheses=True, strict=True)
    facts.sort(key=lambda f: not (f.get("hypothesis") or f["status"] == "hypothesis"))
    return {"items": [_fact(character, fact) for fact in facts],
            "note": "Read only. At most 100 facts are shown." if facts else ""}


_KINDS = {"autonomous": "Her reflection", "outcome": "What an action did",
          "decision": "Your decision", "correction": "Your correction"}


def _entry(entry, disputed) -> dict:
    tools = entry.get("tools")
    return _item(entry["id"], _KINDS.get(entry.get("kind"), "Entry"), hers=entry.get("kind") == "autonomous",
                 tag="Disputed" if entry["id"] in disputed else "", ref=entry["id"], fields=[
                     ("", entry.get("content"), entry.get("kind") == "autonomous"),
                     ("Tools that ran", (", ".join(tools) or "none") if isinstance(tools, list) else None, False),
                     ("Tried, not run", ", ".join(entry.get("refused") or []), False),
                     ("When", _when(entry.get("recorded_at")), False)])


def _journal(ctl, character) -> dict:
    entries = get_reflection_log_store(character).list()
    disputed = {e.get("corrects") for e in entries}
    return {"items": [_entry(e, disputed) for e in entries[:20]]}


SECTIONS = (  # id, title, reader, what an empty one says
    ("waiting", "Waiting for you", _waiting, "Nothing is waiting for you."),
    ("now", "What she is doing", _now, ""),
    ("goals", "Goals", _goals, "She has no open goals."),
    ("home", "Her home", _home, ""),
    ("personality", "Personality", _personality, ""),
    ("memory", "What she remembers", _memory, "No facts stored."),
    ("journal", "Journal", _journal, "The journal is empty."),
    ("decided", "Past requests", _decided, "No finished requests."),
)


def _clean(value, unsafe):
    """Every text is made harmless to read: no hidden direction characters, no tokens."""
    if isinstance(value, str):
        return redact(unsafe.sub(lambda m: f"\\u{ord(m.group()):04x}", value))
    if isinstance(value, dict):
        return {key: item if key in _VERBATIM else _clean(item, unsafe) for key, item in value.items()}
    return [_clean(item, unsafe) for item in value] if isinstance(value, list) else value


def _section(ctl, character, section_id, title, read, empty) -> dict:
    result = {"id": section_id, "title": title, "note": "", "empty": empty, "items": [], "actions": []}
    try:
        result.update(read(ctl, character))
    except Exception as e:  # noqa: BLE001 - one unreadable store must not hide the Stop button
        result["error"] = f"Could not read this ({type(e).__name__}). Check: sarah_ctl.py status"
    return result


def _status(ctl) -> dict:
    code = ctl._daemon_status()[0]
    record = ctl.operator_stop.current()
    return {"running": {0: "She is running", 1: "She is not running"}.get(code, "She is running with problems"),
            "stopped": record is not None,
            "stop_line": "" if record is None else ctl._stop_status()[1]}


def state(ctl, character) -> dict:
    answer = {"status": _status(ctl),
              "sections": [_section(ctl, character, *row) for row in SECTIONS]}
    return _clean(answer, ctl._NOT_FOR_TERMINALS)
