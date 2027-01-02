"""What comes of a thought, by rule: it lands in her own stores or it is nothing."""
from datetime import datetime
import logging
import re

from modules.inner_world import asking, store as home_store
from modules.memory import local_mark
from modules.mind import taste
from modules.mind.subjects import RULES, Subject
from modules.soul.goals import own_goals, roots
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state

logger = logging.getLogger("Musing")


def _open_wants(character: str, action: str) -> list:
    return [goal for goal in get_goal_store(character).list_active(limit=None)
            if (goal.get("cause") or {}).get("kind") == "home" and goal["cause"]["subject"] == action]


def _possible(character: str, action: str):
    """(home, state) when she can do that there now."""
    lived = action and roots._home_of(character)
    if not lived or lived[1]["paused"] or not asking.possible(*lived, action):
        return None
    return lived


def opinion(character: str, subject: Subject, take: str, mind) -> bool:
    if take == "flat" or subject.source in ("pair", "want"):
        return False
    why = subject.slots.get("found") or "I thought it over"
    return taste.form(character, subject.what, 1 if take == "for" else -1, why)


def want(character: str, subject: Subject, take: str, mind) -> bool:
    lived = _possible(character, subject.action)
    if not lived or _open_wants(character, subject.action):
        return False
    home, state = lived
    now = datetime.now()

    def choose(goals):
        mine = [g for g in goals.values() if g.get("origin") == own_goals.SELF]
        if not own_goals.may_start(mine, now):
            return None
        cause = {"kind": "home", "subject": subject.action, "since": state["world_seconds"],
                 "why": f"I thought about {subject.what}"}
        title = own_goals.HOME_TEMPLATE["title"].format(subject=home["actions"][subject.action]["label"])
        return {**own_goals.new_fields(own_goals.HOME_TEMPLATE, now, cause), "title": title}

    return bool(get_goal_store(character).create_chosen(choose))


def drop(character: str, subject: Subject, take: str, mind) -> bool:
    open_ones = _open_wants(character, subject.action) if subject.action else []
    for goal in open_ones:
        get_goal_store(character).abandon_goal(goal["goal_id"], "I thought better of it.",
                                               audit_actor=own_goals.SELF)
    return bool(open_ones)


def plan(character: str, subject: Subject, take: str, mind) -> bool:
    lived = _possible(character, subject.action)
    if not lived:
        return False
    state = lived[1]
    if state["asked"] and state["asked"]["seq"] > state["answered"]:  # what he asked is not overridden
        return False
    home_store.ask(character, subject.action, own=True)
    return True


def wonders(subject: Subject) -> str:
    """The thing of the real world it makes her curious about."""
    return next((topic for words, topic in RULES["wonders"]
                 if re.search(rf"\b(?:{words})", subject.what)), "")


def wonder(character: str, subject: Subject, take: str, mind) -> bool:
    """An interest of her own, which she then reads up on by herself (#186)."""
    topic, identity = wonders(subject), get_identity_state(character)
    if not topic or topic in identity.to_dict()["interests"]:
        return False
    return identity.add_interest(topic, dated=True, why=f"I thought about {subject.what}", basis=taste.OWN)


def tell(character: str, subject: Subject, take: str, mind) -> bool:
    if subject.source not in RULES["tellable"] or not subject.slots.get("found"):
        return False
    with edit_state(character) as state:
        kept = [row for row in state.get("to_tell", []) if row[0] != subject.what]
        row = [subject.what, subject.slots.get("found", ""), local_mark.on()]
        state["to_tell"] = [*kept, row][-RULES["to_tell"]:]
    return True


def nothing(character: str, subject: Subject, take: str, mind) -> bool:
    return True


_DOES = {"opinion": opinion, "want": want, "drop": drop, "plan": plan, "tell": tell, "wonder": wonder,
         "nothing": nothing}


def follow(character: str, subject: Subject, take: str, mind, turn: int) -> str:
    """The first consequence that takes, starting elsewhere in the list each time."""
    may = RULES["may"][subject.source][take]
    for number in range(len(may)):
        name = may[(turn + number) % len(may)]
        try:
            if _DOES[name](character, subject, take, mind):
                return name
        except (OSError, ValueError) as e:
            logger.warning("A thought led nowhere: %s", type(e).__name__)
    return "nothing"
