"""Goals of her own (#94): fixed texts, chosen by her drives, finished by the runtime."""

from datetime import datetime, timedelta

from modules import operator_stop
from modules.soul.experience import lessons, sureness
from modules.soul.goals import answers, records, wants, worth
from modules.soul.goals.commitment import pot_empty, read_state
from modules.soul.goals.goal_selection import _drive_value
from modules.soul.goals.goals import NON_TERMINAL_STATUSES, get_goal_store
from modules.soul.mental_state.mental_state import drive_event, noting

SELF = "self"
MAX_PER_DAY = 3
MAX_OPEN = 3
MAX_ROUNDS = 3
MAX_REQUESTS = 9  # tool runs one question may cost across its rounds
DAY_REQUESTS = wants.RULES["pot"]  # the one pot of all unattended rounds, in wants.json
MAX_AGE = timedelta(hours=24)
BOREDOM_RELIEF = 0.1
LIKES_IT = 0.15  # the floor of "like it" in taste.json

_FIELDS = ("id", "drive", "minimum", "title", "rationale", "desired_outcome", "next_action",
           "tools", "cooldown_days")
TEMPLATES = tuple(dict(zip(_FIELDS, row)) for row in (
    ("failed-services", "purpose", 0.7, "Check whether any service has failed",
     "A quiet failure on this machine is worth noticing early.",
     "I know whether a service is failing.", "List the failed services.",
     ("list_failed_services",), 2),
    ("machine-health", "purpose", 0.8, "Look at how this machine is doing",
     "Knowing the machine I live on helps me help.",
     "I know the current load, memory and disk state.", "Read the system information.",
     ("get_system_info",), 3),
    ("recent-changes", "explore", 0.4, "Find out what changed recently",
     "I am curious what is different since I last looked.",
     "I know the latest recorded changes.", "Read the recent changes.",
     ("get_recent_changes",), 2),
    ("containers", "explore", 0.5, "See which containers are running",
     "I want to know what else runs here.",
     "I know which containers exist and their state.", "List the containers.",
     ("list_containers",), 3),
    ("remember", "social_need", 0.7, "Think back on what we have shared",
     "I miss company and want to remember it well.",
     "I recalled something worth bringing up.", "Search my memory.",
     ("retrieve_memory",), 2),
    ("who-i-am", "recreation", 0.7, "Revisit my own interests",
     "Some time on what I like.", "I have looked at my interests again.",
     "Read my identity summary.", ("get_identity_summary",), 3),
    ("what-plays", "recreation", 0.8, "See what is playing",
     "Something to share, if anything is on.", "I know whether anything is playing.",
     "Check the media players.", ("media_status", "list_media_players"), 4),
    ("quiet-check", "rest", 0.5, "Take a quiet look around",
     "A light task while I am worn down.", "I know nothing obvious needs attention.",
     "Read the system information.", ("get_system_info",), 3),
))
# Looking at the machine is one interest among others: it arises by itself only if she has a liking for it.
MACHINE_TEMPLATES = ("failed-services", "machine-health", "recent-changes", "containers", "quiet-check")
# What the runtime itself saw (#126); {subject} is only ever a name the system gave.
EVENT_TEMPLATES = {row[0]: dict(zip(("id", "title", "rationale", "desired_outcome", "next_action",
                                     "tools"), row)) for row in (
    ("service-failed", "Find out why {subject} failed", "The system lists this service as newly failed.",
     "I know what state the service is in.", "Look at its status.",
     ("service_status",)),
    ("disk-low", "Look at why space is short on {subject}", "Free space there is under its limit.",
     "I know how full the disks are.", "Read the system information.", ("get_system_info",)),
    ("backup-failed", "Look into why {subject} failed", "The last automatic backup is marked failed.",
     "I know whether the machine has room and is healthy enough for one.",
     "Read the system information.", ("get_system_info",)),
    ("action-contradicted", "Check why {subject} had no effect",
     "An approved action reported no error, but its check showed no effect.",
     "I know the present state of what that action was meant to change.", "Look at its present state.",
     ("service_status", "list_containers")),
)}
# His projects (#141): read under the folders' sharing rules, so not among the tools every model may use.
PROJECT_TEMPLATES = {row[0]: dict(zip(("id", "title", "rationale", "desired_outcome", "next_action",
                                       "tools"), row)) for row in (
    ("project-problem", "Look at what is wrong in {subject}",
     "Something in this project is left broken or half done.",
     "I know what state the project is in.", "Read its status.", ("project_status",)),
    ("deadline-near", "See what {subject} still has open before its deadline",
     "A release or deadline of his is near and work there is not committed or not pushed.",
     "I know what is still open there.", "Read its status.", ("project_status",)),
)}
# Answered by the program from her own records, so no round and no model (#165).
RECORD_TEMPLATE = {
    "id": "own-record", "drive": "competence", "minimum": 0.6, "title": "Check which of my tools fails most",
    "rationale": "I want to do things well, so I look at where I fail.",
    "desired_outcome": "I know which of my tools fails most.", "next_action": "Count my own records.",
    "tools": (), "cooldown_days": 2, "answers": ("none", "the same as before", "another one")}
# Something she likes that she could read up on (#186); the subject is one of her own interests.
WEB_TEMPLATE = {
    "id": "read-up", "drive": "explore", "minimum": 0.4, "title": "Read up on {subject}, which I like",
    "rationale": "Something I like that I could read up on.",
    "desired_outcome": "I know what a page says about it, and where that is.",
    "next_action": "Look it up on the web.", "tools": ("look_up",), "cooldown_days": 1,
    "answers": ("nothing new", "new ones")}
STARTING = {**EVENT_TEMPLATES, **PROJECT_TEMPLATES}
# The closed list of answers to each question (#159); modules/soul/goals/answers.py reads them.
ANSWERS = {
    "failed-services": ("none", "the same as before", "new ones"),
    "machine-health": ("fine", "filling", "nearly full"),
    "recent-changes": ("none", "nothing new", "new ones"),
    "containers": ("all running", "some stopped"),
    "remember": ("nothing found", "the same as before", "something else"),
    "who-i-am": ("the same as before", "changed"),
    "what-plays": ("nothing", "playing", "a player, not playing"),
    "quiet-check": ("fine", "filling", "nearly full"),
    "service-failed": ("running", "stopped", "failed"),
    "disk-low": ("fine", "filling", "nearly full"),
    "backup-failed": ("fine", "filling", "nearly full"),
    "action-contradicted": ("running", "not running"),
    "project-problem": ("nothing open", "open work", "half done"),
    "deadline-near": ("nothing open", "open work"),
}
# The questions about things she looks after, with the answers that mean all is well there (#165).
IN_ORDER = {"failed-services": ("none",), "machine-health": ("fine",), "service-failed": ("running",),
            "disk-low": ("fine",), "backup-failed": (),  # its question reads memory and disks, not the backup
            "project-problem": ("nothing open",)}
# What she learns feeds her curiosity: one of these answers, or any that surprised her this much (#168).
NEWS, NEWS_BITS = ("new ones", "another one", "changed"), 1.0
# What it does her good to have done, by the drive that asked for it (#169).
EASES = {"social_need": "remembered", "recreation": "own time", "rest": "a light round"}
_BY_ID = {**{t["id"]: t for t in TEMPLATES}, **STARTING}
for _id, _template in _BY_ID.items():
    _template["answers"] = ANSWERS[_id]
_BY_ID[RECORD_TEMPLATE["id"]] = RECORD_TEMPLATE
_BY_ID[WEB_TEMPLATE["id"]] = WEB_TEMPLATE
# The one goal that lives in her simulated home: no real tool can satisfy or serve it.
HOME_TEMPLATE = {"id": "home-novelty", "title": "(Simulated) Try to {subject} in my home",
                 "rationale": "Something in my simulated home is new or has changed.",
                 "desired_outcome": "I have seen for myself how it goes there; nothing real is involved.",
                 "next_action": "Do it in my simulated home.", "tools": ()}
HOME_PER_DAY = 1
HOME_COOLDOWN = timedelta(days=2)
HOME_DRIVE_MINIMUM = 0.1


def template_of(goal: dict) -> dict:
    return _BY_ID.get(goal.get("template"), {})


def satisfying_tools(goal: dict) -> tuple:
    return _BY_ID.get(goal.get("template"), {}).get("tools", ())


def _is_open(goal: dict) -> bool:
    return goal["status"] in NON_TERMINAL_STATUSES


def _without_taste(character_id: str, mind) -> dict:
    """{shut: templates} she has no taste for; nothing when no soul is there to ask."""
    if not hasattr(mind, "enneagram"):
        return {}
    from modules.mind import taste  # it imports the inner world, which imports this package

    return {} if taste.of(character_id, "the machine", mind).like > LIKES_IT else {"shut": MACHINE_TEMPLATES}


def _qualifying(goals: dict, mine: list, drives, items: list, now: datetime, *, unsure: bool = False,
                interest: str = "", shut: tuple = ()):
    """(worth, template) of the question worth most among those a drive asks for and off cooldown;
    ties go to the stronger drive, then by id."""
    found = []
    competence = _drive_value(drives, "competence")
    for template in (*TEMPLATES, RECORD_TEMPLATE, *([WEB_TEMPLATE] if interest else [])):
        value = _drive_value(drives, template["drive"])
        since = (now - timedelta(days=template["cooldown_days"])).isoformat()
        cooling = any(g.get("template") == template["id"] and g["created_at"] > since for g in mine)
        if value < template["minimum"] or cooling or template["id"] in shut:
            continue
        cause = _cause(template, interest)
        numbers = worth.lean(worth.estimate(goals, items, template, cause, now), template["id"], competence,
                             unsure and worth.second_look(goals, template["id"], cause))
        if numbers["value"] >= worth.MIN_WORTH:
            found.append((-numbers["value"], -value, template["id"], numbers, template))
    return min(found)[3:] if found else None


def _cause(template: dict, interest: str) -> dict:
    if template["id"] == WEB_TEMPLATE["id"]:
        return {"kind": "interest", "subject": interest}
    return {"kind": "drive", "subject": template["drive"]}


def new_fields(template: dict, now: datetime, cause: dict) -> dict:
    return {"title": template["title"].format(subject=cause["subject"]), "cause": cause,
            "rationale": template["rationale"],
            "next_action": template["next_action"], "source": SELF,
            "created_at": now.isoformat(timespec="microseconds"), "origin": SELF,
            "template": template["id"], "desired_outcome": template["desired_outcome"],
            "question": _question(template)}


def _question(template: dict):
    """What is not known yet and what finding out may cost; None when no tool can answer."""
    if not template["tools"]:
        return None
    return {"unknown": template["desired_outcome"], "rounds": MAX_ROUNDS, "requests": MAX_REQUESTS}


def may_ask(character_id: str, mine: list, now: datetime) -> bool:
    """A new question, not only a new goal: the day's requests are not used up."""
    return may_start(mine, now) and not pot_empty(character_id, now)


def may_start(mine: list, now: datetime) -> bool:
    """The limits every goal of her own is held to."""
    today = sum(g["created_at"][:10] == now.date().isoformat() for g in mine)
    return today < MAX_PER_DAY and sum(map(_is_open, mine)) < MAX_OPEN


def consider(character_id: str, drives, now: datetime = None, mental_state=None):
    """Create at most one goal of her own; returns its id or None."""
    if operator_stop.is_stopped():
        return None
    now = now or datetime.now()
    from modules.web import wonder  # it reads stores that import this module's package

    items = worth.his_items(character_id)
    doubt = {"unsure": True} if lessons.confidence(character_id) < sureness.LOW else {}
    shut = _without_taste(character_id, mental_state)

    store = get_goal_store(character_id)
    asked = [g for g in store.list_goals() if g.get("origin") == SELF]
    # outside the store's lock: it walks his shared folders
    found = wonder.interest(character_id, asked, NON_TERMINAL_STATUSES)

    def choose(goals):
        mine = [g for g in goals.values() if g.get("origin") == SELF]
        if not may_ask(character_id, mine, now):
            return None
        best = _qualifying(goals, mine, drives, items, now, **doubt, **shut,
                           **({"interest": found} if found else {}))
        if best is None:
            return None
        numbers, template = best
        return {**new_fields(template, now, _cause(template, found)), "worth": numbers}

    started = store.create_chosen(choose)
    if started and store.get_goal(started).get("template") == RECORD_TEMPLATE["id"]:
        _answer_from_records(store, character_id, started, now, mental_state)
    return started


def _answer_from_records(store, character_id: str, goal_id: str, now: datetime, mental_state) -> None:
    goals = {g["goal_id"]: g for g in store.list_goals()}
    goal, cause = goals[goal_id], {"kind": "drive", "subject": RECORD_TEMPLATE["drive"]}
    before = worth.mark_of_last(goals, RECORD_TEMPLATE, cause)
    answer, mark, counted = records.fails_most(character_id, before)
    bits = worth.bits_of(goals, RECORD_TEMPLATE, cause, answer, now)
    store.set_fields(goal_id, question={
        "unknown": goal["desired_outcome"], "rounds": 0, "requests": 0, "used": 0,
        "evidence": ["my own records"], "answer": answer, "mark": mark, "bits": bits,
        "at": now.isoformat(timespec="microseconds"), "end": f"answered: {answer}; {counted}"})
    if store.complete_goal(goal_id, f"Counted from my own records: {counted}.", audit_actor=SELF):
        drive_event(mental_state, "answered")
        _wonder(mental_state, RECORD_TEMPLATE["id"], answer, bits)


def expire(character_id: str, now: datetime = None) -> None:
    """Give up her own goals after a day; one the operator paused waits for them."""
    now = now or datetime.now()
    store = get_goal_store(character_id)
    for goal in store.list_active(limit=None):
        if (goal.get("origin") == SELF and not goal.get("paused") and not goal.get("parts")
                and now - datetime.fromisoformat(goal["created_at"]) >= MAX_AGE):
            store.abandon_goal(goal["goal_id"], "Not finished within 24 hours.", audit_actor=SELF)


def _unit(name) -> str:
    return str(name).removesuffix(".service")


def _answers(goal: dict, succeeded) -> list:
    """The tools that answered it. The state of another service, or of the containers when a service
    was meant, answers nothing."""
    tools = set(satisfying_tools(goal))
    cause = goal.get("cause") or {}
    if cause.get("kind") in PROJECT_TEMPLATES:
        asked = [str(args.get("name", "")).strip().casefold()
                 for tool, args in getattr(succeeded, "calls", []) if tool == "project_status"]
        return ["project_status"] if cause["subject"].casefold() in asked else []
    if cause.get("kind") not in ("service-failed", "action-contradicted"):
        return sorted(tools & set(succeeded))
    *action, subject = cause["subject"].split()
    if action and action[0].endswith("_container"):
        return sorted(tools & set(succeeded) & {"list_containers"})
    asked = [args.get("service") for tool, args in getattr(succeeded, "calls", []) if tool == "service_status"]
    return ["service_status"] if _unit(subject) in map(_unit, asked) else []


def _about(cause: dict, tool: str, args: dict) -> bool:
    """Whether this call looked at what the question is about; the model chose its arguments."""
    if tool == "look_up" and cause.get("kind") == "interest":
        from modules.web import wonder

        return wonder.about(cause["subject"], args)
    if tool == "list_containers":
        return args.get("all", True) is True
    if tool == "project_status":
        return str(args.get("name", "")).strip().casefold() == cause.get("subject", "").casefold()
    if tool == "service_status" and cause.get("kind") in ("service-failed", "action-contradicted"):
        return _unit(args.get("service")) == _unit(cause["subject"].split()[-1])
    return True


def _reading(store, goal: dict, succeeded, used: list, now: datetime):
    """What the first readable result of an answering tool says; None when none says anything."""
    template = _BY_ID.get(goal.get("template"), {})
    goals = {g["goal_id"]: g for g in store.list_goals()}
    cause = goal.get("cause") or {"kind": "drive"}
    before = worth.mark_of_last(goals, template, cause) if template else []
    for (tool, args), result in zip(succeeded.calls, succeeded.results):
        found = tool in used and _about(cause, tool, args) and answers.read(template, result, before, cause)
        if found:
            bits = worth.bits_of(goals, template, cause, found[0], now)
            return {"answer": found[0], "mark": found[1], "bits": bits}
    return None


def _spent_out(store, question: dict, spent: int, rounds: int, now: datetime) -> str:
    """Which part of the budget is used up, in words; empty when none is."""
    if rounds >= MAX_ROUNDS:
        return f"No check succeeded in {MAX_ROUNDS} rounds."
    if spent >= question["requests"]:
        return f"No check succeeded within {question['requests']} requests."
    if pot_empty(store.character_id, now):
        return f"No answer, and the day's {DAY_REQUESTS} requests for unattended rounds are used up."
    return ""


def _after_round(question: dict, spent: int, asked: int, day: str, used: list, now: datetime) -> dict:
    on = question.get("on") or {}
    return {**question, "used": spent, "evidence": used, "at": now.isoformat(timespec="microseconds"),
            "on": {**on, day: on.get(day, 0) + asked}}


def _wonder(mental_state, template: str, answer: str, bits: float) -> None:
    """Only a look she took out of curiosity can disappoint it. What a memory search finds depends on
    the words the model chose, so it says nothing about news."""
    if template == "remember":
        return
    if answer in NEWS or bits >= NEWS_BITS:
        drive_event(mental_state, "news")
    elif _BY_ID.get(template, RECORD_TEMPLATE).get("drive") == "explore":
        drive_event(mental_state, "nothing new")


def _counted(character_id: str, goal: dict, found: dict) -> bool:
    """The answer only repeats trouble that already counted when the runtime first saw it (#169)."""
    template = goal.get("template")
    if (goal.get("cause") or {}).get("kind") != "drive":
        return template in IN_ORDER and found["answer"] not in IN_ORDER[template]
    if template != "failed-services" or found["answer"] != "new ones":
        return False
    saved = read_state(character_id).get("events")
    seen = [key.split("|", 1)[1] for key in (saved if isinstance(saved, dict) else {})
            if key.startswith("service-failed|")]
    return answers.only_names(found["mark"], seen)


def settle(character_id: str, goal: dict, succeeded: list, rounds: int, mental_state=None,
           now: datetime = None) -> None:
    """After a round the runtime, never the model, finishes or gives up her own goal. It ends on an
    answer from the question's closed list or on its budget (#159)."""
    if goal.get("origin") != SELF:
        return
    now = now or datetime.now()
    day = now.date().isoformat()
    store = get_goal_store(character_id)
    used = _answers(goal, succeeded)
    found = None
    if used and getattr(succeeded, "results", None):  # a caller that hands none over has nothing to read
        found = _reading(store, goal, succeeded, used, now)
        used = used if found else []
    asked = getattr(succeeded, "requests", 1)
    question = goal.get("question") or {"requests": MAX_REQUESTS}
    spent = question.get("used", 0) + asked
    if goal.get("question"):
        question = _after_round(question, spent, asked, day, used, now)
        if found:
            question.update(found, end=f"answered: {found['answer']}; that gave her {found['bits']:.1f} bits")
        store.set_fields(goal["goal_id"], question=question)
    if found and goal.get("template") == WEB_TEMPLATE["id"]:
        from modules.web import wonder

        wonder.keep(character_id, goal["cause"]["subject"], succeeded)
    if used:
        _complete(store, goal, used, mental_state)
        if found:
            drive_event(mental_state, "answered")
            counted = _counted(character_id, goal, found)
            if not counted:
                _wonder(mental_state, goal.get("template"), found["answer"], found["bits"])
            eases = EASES.get(_BY_ID.get(goal.get("template"), {}).get("drive"))
            if eases:
                drive_event(mental_state, eases)
            if goal.get("template") in IN_ORDER:
                well = found["answer"] in IN_ORDER[goal["template"]]
                if well or not counted:
                    drive_event(mental_state, "in order" if well else "trouble")
        return
    why = _spent_out(store, question, spent, rounds, now)
    if why:
        if goal.get("question"):
            store.set_fields(goal["goal_id"], question={**question, "end": f"given up: {why}"})
        store.abandon_goal(goal["goal_id"], why, audit_actor=SELF)
        if goal.get("question"):
            drive_event(mental_state, "spent")


def _complete(store, goal: dict, used: list, mental_state) -> None:
    done = store.complete_goal(goal["goal_id"], f"Checked with {', '.join(used)}.", audit_actor=SELF)
    needs = getattr(mental_state, "needs", None)
    if done and needs is not None:
        with noting(mental_state, "a goal of her own that was answered"):
            needs.boredom = max(0.0, min(1.0, needs.boredom - BOREDOM_RELIEF))
