"""A round nobody asked for and nothing came of outside: one thing from her own records."""
from collections import Counter
from datetime import datetime
import logging

from modules.inbox.store import OPERATOR
from modules.memory import conversation, local_mark
from modules.soul import feelings
from modules.soul.experience import lessons
from modules.soul.experience.postconditions import CONTRADICTED
from modules.soul.goals import roots
from modules.soul.reflection_log import reflection_log

logger = logging.getLogger("Musing")
STREAK = 3
HABIT_DAYS = 3


def _home(character_id, mind, local, now):
    lived = roots._home_of(character_id)
    if not lived:
        return None
    home, state = lived
    day = (home["clock_start"] + state["world_seconds"]) // 86400
    rows = [r for r in state["history"] if (home["clock_start"] + r["at"]) // 86400 == day]
    if not rows:
        return None
    last = str(rows[-1].get("noticed") or "")
    return "home", {"n": len(rows), "found": last}


def _feeling(character_id, mind, local, now):
    words = feelings.words(mind) if hasattr(mind, "feelings") else ""
    return ("feeling", {"found": words}) if words else None


def _talk(character_id, mind, local, now):
    turns = conversation.recent_turns(character_id, OPERATOR, local_model=local)
    today = [t for t in turns if datetime.fromtimestamp(t["at"]).date() == now.date()]
    return ("talk", {"n": len(today)}) if len(today) > 1 else None


def _lesson(character_id, mind, local, now):
    rows = local_mark.visible(lessons.peek(character_id)["subjects"])
    failed = Counter()
    for row in rows:
        failed[row["tool"].replace("_", " ")] += sum(r["verdict"] == CONTRADICTED for r in row["results"])
    tool, count = max(failed.items(), key=lambda item: item[1], default=("", 0))
    return ("lesson", {"what": tool, "n": count}) if count > 1 else None


def _streak(character_id, mind, local, now):
    entries = reflection_log.get_reflection_log_store(character_id).list()
    outcomes = [e["outcome"] for e in local_mark.visible(entries) if e.get("outcome")]
    run = next((n for n, outcome in enumerate(outcomes) if outcome != outcomes[0]), len(outcomes))
    if run < STREAK:
        return None
    return "streak", {"n": run, "found": "well" if outcomes[0] == "success" else "wrong"}


def _habit(character_id, mind, local, now):
    turns = conversation.recent_turns(character_id, OPERATOR, local_model=local)
    stamps = [datetime.fromtimestamp(t["at"]) for t in turns]
    days = {s.date() for s in stamps if s.hour == now.hour}
    return ("habit", {"n": now.hour}) if len(days) >= HABIT_DAYS else None


SOURCES = (_home, _feeling, _talk, _lesson, _streak, _habit)


def facts(character_id: str, mind, local: bool, now: datetime = None) -> list:
    """(group, slots) of everything in her records there is to turn over now."""
    now, found = now or datetime.now(), []
    for source in SOURCES:
        try:
            fact = source(character_id, mind, local, now)
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning("Could not look back: %s", type(e).__name__)
            continue
        if fact:
            found.append(fact)
    return found
