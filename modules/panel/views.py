"""What the panel shows, read through the same stores and functions the command line uses.

A later feature is one reader and one row in SECTIONS; the shape of an item is in shape.py."""
import hashlib
import json
import re
from datetime import datetime

from modules import operator_stop, spare_voice
from modules.inner_world import store as inner_world_store
from modules.inner_world.config import inner_world_enabled
from modules.inner_world.home import load_home
from modules.inner_world.report import operator_view
from modules.inner_world.world import clock_text, weather_at
from modules.files import shared
from modules.llmClient import LLMClient
from modules.memory import forget_left
from modules.memory import remember
from modules.memory.semantic_memory import get_semantic_store, source_kind_label
from modules.panel import sections
from modules.panel.shape import action as _action
from modules.panel.shape import item as _item
from modules.panel.words import date_word, model_line, person, sentence, time_left, when
from modules.perception import screen_grant
from modules.redaction import redact
from modules.memory import local_mark
from modules.soul.action_proposals import alternatives, rehearsal
from modules.soul.action_proposals.action_proposals import PENDING_STATUSES
from modules.soul.experience import postconditions
from modules.soul.goals import seen as goal_seen
from modules.soul.goals.commitment import is_overdue, read_state
from modules.soul.goals import family
from modules.soul.goals.goals import UNATTENDED, get_goal_store
from modules.soul.identity_state.identity_state import of_someone_else
from modules.soul.goals import steps as goal_steps
from modules.soul.goals import word
from modules.soul.reflection_log.reflection_log import get_reflection_log_store

_VERBATIM = ("code", "args")  # exact arguments stay exact; they are already plain ASCII
_HER_KINDS = ("inferred", "generated")


def seen(entry: dict) -> str:
    """Changes when anything the owner decides on changes, so an old click is refused."""
    keys = ("id", "tool", "args", "status", "expires_at", "person_id", "goal_id", "rationale", "evidence")
    return hashlib.sha256(json.dumps([entry.get(k) for k in keys], sort_keys=True).encode()).hexdigest()


def _args(entry) -> str:
    return json.dumps(entry.get("args", {}), indent=2, sort_keys=True)


def _decision_actions(entry) -> list:
    tool, known = entry["tool"], {"id": entry["id"], "seen": seen(entry)}
    asked = f"“{sentence(tool, entry.get('args'))}” ({tool})"
    reject = _action("Reject", "proposal.reject", danger=True,
                     confirm=f"Reject {asked}? It can never run after that.", **known)
    if entry["status"] == "approved":
        return [_action("Run now", "proposal.run",
                        confirm=f"Run {asked} now, once, with exactly the arguments shown?", **known), reject]
    return [_action("Approve", "proposal.approve",
                    confirm=f"Approve {asked} with exactly the arguments shown? This does not run it.",
                    **known), reject]


def _tried(entry) -> str:
    said = rehearsal.line(entry) if entry["status"] in PENDING_STATUSES else ""
    return said and said + local_mark.label(entry)


def _compared(entry) -> str:
    found = entry.get(rehearsal.FIELD) if entry["status"] in PENDING_STATUSES else None
    said = "\n".join(alternatives.lines(found))
    return said and said + local_mark.label(entry)


def _proposal(character, entry, tag, actions=()) -> dict:
    said = sentence(entry["tool"], entry.get("args"))
    title = f"She wants to use {said}" if said == entry["tool"] else f"She wants to: {said}"
    return _item(entry["id"], title, tag=tag, ref=entry["id"], tool=entry["tool"],
                 code=_args(entry), actions=actions, fields=[
                     ("Her reason", entry.get("rationale"), True),
                     ("Her evidence", entry.get("evidence"), True),
                     ("Compared in a model, nothing was run", _compared(entry), False)], facts=[
                     ("For", person(character, entry.get("person_id"))),
                     ("Risk", str(entry.get("risk_category") or "").replace("_", " ")),
                     ("Before you decide", _tried(entry)),
                     ("Cannot tell whether it happened, look at", entry.get("look")),
                     ("Expires", time_left(entry.get("expires_at")))])


def _waiting(ctl, character) -> dict:
    store = ctl._store(character)
    items = [_proposal(character, e, "Interrupted: outcome unknown") for e in store.list_interrupted()]
    for entry in store.list_pending(limit=200):
        tag = "Approved, not run yet" if entry["status"] == "approved" else "Waiting for your decision"
        items.append(_proposal(character, entry, tag, _decision_actions(entry)))
    items += sections.profile_changes(character)
    note = ""
    if any(item["tag"].startswith("Interrupted") for item in items):
        note = ("Check what an interrupted action really did, then record it: "
                "sarah_ctl.py resolve <id> succeeded or failed.")
    return {"items": items, "note": note}


def _past(entry) -> dict:
    fields = [("Your note", entry.get("decision"), False),
              ("Result, from the tool", entry.get("outcome"), False)]
    facts = [("Asked", when(entry.get("created_at")))]
    if entry.get("outcome_recorded_at"):
        facts.append(("Effect", postconditions.verdict_line(entry.get("verification"))))
    return _item(entry["id"], sentence(entry["tool"], entry.get("args")), tool=entry["tool"],
                 tag=entry["status"].capitalize(), ref=entry["id"], code=_args(entry), fields=fields,
                 facts=facts)


def _decided(ctl, character) -> dict:
    entries = ctl._store(character).list(limit=200)
    return {"items": [_past(e) for e in entries if e["status"] not in PENDING_STATUSES][:8]}


def _doing(ctl, character, code) -> list:
    record = ctl.watchdog.heartbeat_snapshot(ctl.watchdog.DEFAULT_HEARTBEAT_PATH) or {}
    current = read_state(character)["current"]
    goal = get_goal_store(character).get_goal(current) if current else None
    last = next((e for e in get_reflection_log_store(character).list() if e.get("kind") == "autonomous"), {})
    doing = [("Task", record.get("task") if code != 1 else None, False),
             ("Goal she is on", (goal or {}).get("title"), False),
             ("Last reflection", last.get("content"), True),
             ("Reflected", last and when(last.get("recorded_at")), False)]
    return doing if any(text for _, text, _ in doing) else [("", "Nothing recorded yet.", False)]


def _model() -> dict:
    client = LLMClient.from_node_config()
    raw = re.sub(r"(://)[^/\s@]+@", r"\1", client.describe_runtime())
    lines = (model_line(client, shared.any_cloud_folder()), spare_voice.line())
    return _item("model", "Model", look="plain", fields=[("", line, False) for line in lines if line],
                 details=[raw, "From the configuration. The model was not contacted."])


def _screen(ctl) -> dict:
    until = screen_grant.expires_at()
    line = (f"She may capture your screen until {when(until.isoformat())}."
            if until and until > datetime.now() else "Nothing is captured: you have not allowed it.")
    if LLMClient.from_node_config().route != "local":
        line = "Nothing is captured: the model is not on this computer."
    return _item("screen", "Screen", look="plain", fields=[("", line, False)], details=[ctl._screen_status()])


def _now(ctl, character) -> dict:
    code, daemon, outcomes = ctl._daemon_status()
    doing = _item("doing", "Right now" if code != 1 else "Before she stopped running",
                  fields=_doing(ctl, character, code),
                  details=[f"Process: {daemon}", f"Last outcomes: {outcomes}"])
    return {"items": [doing, _model(), _screen(ctl)]}


def _goal_actions(goal, focus) -> list:
    goal_id, actions, known = goal["goal_id"], [], {"revision": str(goal_seen.revision(goal))}
    if goal_id == focus:
        actions.append(_action("Stop focusing", "goal.unfocus", id=goal_id, **known))
    elif goal.get("person_id") in UNATTENDED and not goal.get("parts"):
        actions.append(_action("Focus", "goal.focus", id=goal_id, **known))
    if goal.get("paused"):
        actions.append(_action("Resume", "goal.resume", id=goal_id, **known))
    else:
        actions.append(_action("Pause", "goal.pause", id=goal_id, **known))
    if goal.get("origin") != "self" and not (goal.get("parts") or {}).get("open"):
        actions.append(_action("Done", "goal.done", id=goal_id, **known))
    actions.append(_action("Drop", "goal.drop", ask="Why drop it?", danger=True, id=goal_id, **known))
    return actions


def _steps(goal) -> str:
    rows = goal.get("steps") or []
    finished = {step["id"] for step in rows if step["state"] in goal_steps.FINISHED}
    return "\n".join(goal_steps.plain(step, finished) for step in rows)


def _goal(character, goal, focus) -> dict:
    own = goal.get("origin") == "self"  # her own goals are fixed texts of the runtime
    checkpoint = goal.get("checkpoint") or {}
    flags = [goal["status"].replace("_", " ").capitalize(),
             "paused" if goal.get("paused") else "", "focus" if goal["goal_id"] == focus else "",
             "overdue" if goal.get("deadline") and is_overdue(goal) else ""]
    return _item(goal["goal_id"], goal["title"], tag=", ".join(filter(None, flags)),
                 ref=goal["goal_id"], actions=_goal_actions(goal, focus), fields=[
                     ("Why", goal.get("rationale"), not own),
                     ("Her answer", word.label(goal), False),
                     ("Next step", goal.get("next_action"), not own),
                     ("Blocked by", "; ".join(goal.get("blockers") or []), True),
                     ("Steps", _steps(goal), any(step.get("proposed") for step in goal.get("steps") or [])),
                     ("Her inference", checkpoint.get("inference"), True)], facts=[
                     ("Progress", goal.get("steps") and goal_steps.progress(goal["steps"])),
                     ("Goals under it", goal.get("parts") and family.progress(goal)),
                     ("Deadline", goal.get("deadline") and date_word(goal["deadline"])),
                     ("Priority", f"{goal.get('priority', 3)} of 5"),
                     ("For", "her own idea" if own else person(character, goal.get("person_id")))])


def _goals(ctl, character) -> dict:
    goals = [goal for goal in get_goal_store(character).list_active(limit=None)
             if not of_someone_else(goal.get("person_id"))]
    focus = read_state(character)["focus"]
    return {"items": [_goal(character, goal, focus) for goal in goals]}


def _home_item(home, state) -> dict:
    now, activity = state["world_seconds"], state["activity"]
    doing = "She is talking with you." if state.get("talk") else "She is resting."
    if activity:
        label = home["actions"][activity["action"]]["label"]
        doing = (f"She is walking over to {label}." if activity["phase"] == "walking"
                 else f"What she is doing: {label}.")
    why = (activity or state["decision"] or {}).get("reason") or "No decision yet."
    weather = weather_at(home, state["seed"], now)
    return _item("home", doing, details=[why, *operator_view(home, state)], fields=[
        ("", f"It is {clock_text(home, now)} in her home, and the weather is {weather}.", False)])


def _home(ctl, character) -> dict:
    if not inner_world_enabled():
        return {"items": [], "empty": "Her simulated home is not enabled."}
    home = load_home()
    state = inner_world_store.read_state(character, home)
    if state is None:
        return {"items": [], "empty": "Enabled. She has not lived there yet.",
                "actions": [_action("Pause her world", "world.pause")]}
    toggle = (_action("Resume her world", "world.resume") if state["paused"]
              else _action("Pause her world", "world.pause"))
    return {"items": [_home_item(home, state)],
            "actions": [toggle], "note": "Simulated. Nothing here happened to real things."}


def _change(row) -> dict:
    what = f"{row['trait'].capitalize()} {row['delta']:+.3f}" if row["trait"] else "All traits"
    actions = []
    if row["trait"] and not row["undone"]:
        actions.append(_action("Undo", "personality.undo", id=str(row["id"]),
                               confirm=f"Undo the change to {row['trait']}?"))
    return _item(f"change-{row['id']}", f"{what}, {when(row['at'])}", look="compact",
                 tag="Undone" if row["undone"] else "", actions=actions,
                 details=[f"Why: {row['why']}", f"Change {row['id']}"])


def _personality(ctl, character) -> dict:
    data, rows = ctl._personality(character)
    bars = [(trait.capitalize(), round(current, 2), base) for trait, base, _, current in rows]
    items = [_item("traits", "Traits now", bars=bars)]
    items += [_change(row) for row in reversed(data["history"][-10:])]
    if data["frozen"]:
        return {"items": items, "note": "Frozen: her experiences change nothing.", "actions": [_action(
            "Unfreeze personality", "personality.unfreeze",
            confirm="Unfreeze her personality? Her experiences can shift it again.")]}
    note = "" if data["history"] else "No changes yet."
    return {"items": items, "note": note, "actions": [_action(
        "Freeze personality", "personality.freeze",
        confirm="Freeze her personality? Her experiences will change nothing until you unfreeze it.")]}


def forget_seen(character, fact, work=None) -> tuple:
    """(what "everywhere" would rewrite, its mark), so a yes covers only what was shown."""
    try:
        goals, items = forget_left.quoting_his(character, [fact["value"]], work)
    except (OSError, ValueError):
        return None, ""
    if not goals and not items:
        return None, ""
    return (len(goals), len(items)), sections.identity_seen([fact["value"], goals, items])


def _saved_actions(character, fact, work=None) -> list:
    """A Forget button for what she saved from his words without asking (#125)."""
    if not remember.saved_unasked(fact):
        return []
    confirm = (f"Forget “{fact['value']}”? Its text is erased here and from recent conversation "
               "and journal. This cannot be undone.")
    actions = [_action("Forget", "memory.forget", confirm=confirm, danger=True, id=str(fact["fact_id"]))]
    counts, seen = forget_seen(character, fact, work)
    if counts:
        both = (f"{confirm} Also rewrite {counts[0]} goal(s) and {counts[1]} inbox item(s) of yours "
                "that quote it?")
        actions.append(_action("Forget everywhere", "memory.forget_everywhere", confirm=both, danger=True,
                               id=str(fact["fact_id"]), seen=seen))
    return actions


def _fact(character, fact, work=None) -> dict:
    about = fact.get("person_id")
    hers = fact.get("source_kind") in _HER_KINDS
    contradiction = fact.get("hypothesis")
    tag = "Open contradiction" if contradiction else "Unconfirmed" if fact["status"] == "hypothesis" else ""
    source = source_kind_label(fact.get("source_kind"))
    if fact.get("source_note"):
        source += f": {fact['source_note']}"
    return _item(f"fact-{fact['fact_id']}", fact["topic"], hers=hers, tag=tag, ref=fact["fact_id"],
                 actions=_saved_actions(character, fact, work), fields=[
        ("Remembered", fact["value"], hers),
        ("She also inferred", contradiction, True)], facts=[
        ("Saved", when(fact["created_at"]) if remember.saved_unasked(fact) else None),
        ("Source", source),
        ("About", person(character, about)),
        ("Confidence", f"{fact['confidence']:.0%}")])


def _memory(ctl, character) -> dict:
    facts = get_semantic_store(character).retrieve(limit=100, max_limit=100, hypotheses=True, strict=True)
    facts = [fact for fact in facts if not of_someone_else(fact.get("person_id"))]
    facts.sort(key=lambda f: (not remember.saved_unasked(f),
                              not (f.get("hypothesis") or f["status"] == "hypothesis")))
    note, work = "Read only. At most 100 facts are shown.", None
    if any(map(remember.saved_unasked, facts)):
        try:
            work = forget_left.his_work(character)
        except (OSError, ValueError):  # his damaged goals do not hide his facts
            work = [], []
        note = "Saved from your words come first and can be forgotten here. At most 100 facts are shown."
    return {"items": [_fact(character, fact, work) for fact in facts], "note": note if facts else ""}


_KINDS = {"autonomous": "Her reflection", "outcome": "What an action did",
          "decision": "Your decision", "correction": "Your correction"}


def _entry(entry, disputed) -> dict:
    tools = entry.get("tools")
    return _item(entry["id"], _KINDS.get(entry.get("kind"), "Entry"), hers=entry.get("kind") == "autonomous",
                 tag="Disputed" if entry["id"] in disputed else "", ref=entry["id"], fields=[
                     ("", entry.get("content"), entry.get("kind") == "autonomous")], facts=[
                     ("When", when(entry.get("recorded_at"))),
                     ("Tools that ran", (", ".join(tools) or "none") if isinstance(tools, list) else None),
                     ("Tried, not run", ", ".join(entry.get("refused") or []))])


def _journal(ctl, character) -> dict:
    entries = get_reflection_log_store(character).list()
    disputed = {e.get("corrects") for e in entries}
    return {"items": [_entry(e, disputed) for e in entries[:20]]}


SECTIONS = (  # id, title, reader, what an empty one says
    ("waiting", "Waiting for you", _waiting, "Nothing is waiting for you."),
    ("now", "What she is doing", _now, ""),
    ("inbox", "Your inbox", sections.inbox, "No open items."),
    ("today", "Today", sections.today, ""),
    ("goals", "Goals", _goals, "She has no open goals."),
    ("quiet", "Quiet time", sections.quiet, ""),
    ("routines", "Routines", sections.routines, "You have no routines."),
    ("workers", "Workers", sections.workers, "No jobs."),
    ("usage", "Usage", sections.requests, ""),
    ("home", "Her home", _home, ""),
    ("personality", "Personality", _personality, ""),
    ("memory", "What she remembers", _memory, "No facts stored."),
    ("opinions", "Opinions and interests", sections.opinions, "She holds none yet."),
    ("about", "Your name and preferences", sections.about_you, "Nothing is kept about you."),
    ("lessons", "What she learned from actions", sections.learned, "No checked experience yet."),
    ("journal", "Journal", _journal, "The journal is empty."),
    ("decided", "Past requests", _decided, "No finished requests."),
    ("bodies", "Her bodies", sections.bodies, "No bodies."),
    ("backups", "Backups", sections.backups, ""),
    ("folders", "Shared folders", sections.folders, "No folders are shared."),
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


def _stop_line() -> str:
    record = operator_stop.current()
    if record is None:
        return ""
    reason = "".join(c if c.isprintable() else " " for c in record["reason"])
    since = record.get("stopped_at")
    return f"Stopped {when(since) if since else 'at an unknown time'}: {reason}"


def _status(ctl) -> dict:
    code = ctl._daemon_status()[0]
    return {"running": {0: "She is running", 1: "She is not running"}.get(code, "She is running with problems"),
            "stopped": operator_stop.is_stopped(), "stop_line": _stop_line()}


def state(ctl, character) -> dict:
    answer = {"status": _status(ctl),
              "sections": [_section(ctl, character, *row) for row in SECTIONS]}
    return _clean(answer, ctl._NOT_FOR_TERMINALS)
