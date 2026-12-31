"""The daily briefing, built only from records that already exist (#112).
No model, and building it sends and records nothing."""
import asyncio
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone

from modules import auto_backup, digest, operator_stop, watchdog
from modules.inbox import schedule, store, view
from modules.inner_world import store as inner_world_store
from modules.inner_world.config import inner_world_enabled
from modules.memory.semantic_memory import get_semantic_store
from modules.panel import words
from modules.redaction import redact
from modules.soul.action_proposals.action_proposals import _interrupted
from modules.soul.goals import controls
from modules.soul.goals.goals import UNATTENDED, get_goal_store
from modules.soul.identity_state.identity_state import of_someone_else
from modules.system import notifications

logger = logging.getLogger("Briefing")

MAX_LINES = 20
MAX_CHARS = 1500
WIDTH = 150
NOTICE_CHARS = 300
NOTICE_WIDTH = 90
NOTICE_TAIL = "sarah_ctl.py brief for the rest"
QUIET_DAY = "Quiet day: nothing needs you and nothing is due."
CHECK_INTERVAL_S = 60
_MODEL = {"signed_out": "signed out", "failed": "not answering", "missing": "not installed",
          "blocked": "on a blocked route", "unsupported": "unable to make decisions"}


def _short(text, width=WIDTH) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[:width - 3] + "..."


def _proposal_line(entry) -> str:
    what = f"{redact(words.sentence(entry['tool'], entry.get('args')))} ({entry['id']})"
    if _interrupted(entry):
        return f"interrupted, outcome unknown: {what}"
    if entry["status"] not in ("proposed", "approved"):
        return ""
    state = "proposal waiting for you" if entry["status"] == "proposed" else "approved, not run yet"
    expires = datetime.fromisoformat(entry["expires_at"]).astimezone()
    return f"{state}: {what}, expires {expires:%a %H:%M}"


def _proposals(character, now):
    return list(filter(None, map(_proposal_line, digest._proposals_of(character))))


def _contradictions(character, now):
    found = sum(not of_someone_else(standing["person_id"])
                for standing, _ in get_semantic_store(character).contradictions())
    return [f"{found} contradiction(s) to settle: sarah_ctl.py contradictions"] if found else []


def _backup(character, now):
    state = auto_backup.health_state(now.astimezone(timezone.utc))
    return {"failed": ["the automatic backup is failing"], "old": ["the last backup is old"]}.get(state, [])


def _stop(character, now):
    record = operator_stop.current()
    return [f"she is stopped: {record['reason']}"] if record else []


def _model(character, now):
    path = os.path.expanduser(watchdog.DEFAULT_HEARTBEAT_PATH)
    if character != "sarah" or not os.path.lexists(path):
        return []
    record = watchdog.heartbeat_snapshot(path)
    if record is None:
        raise ValueError("heartbeat")
    words = _MODEL.get(record.get("model_status"))
    return [f"her model is {words} (the daemon's last check)"] if words else []


def _item_line(item, now) -> str:
    today, at, due = now.date().isoformat(), item.get("at", ""), item["due"]
    clock = f" at {at}" if at else ""
    passed = due == today and at and schedule.moment(now.date(), at) < now.timestamp()
    if due and (due < today or passed):
        head = f"overdue since {due}{clock}"
    elif due == today:
        head = f"due today{clock}"
    elif item["next_step"]:
        head = "next step"
    else:
        return ""
    step = f" - next: {item['next_step']}" if item["next_step"] else ""
    return f"{head}: #{item['id']} {_short(item['text'], 80)}{step}"


def _own_items(character) -> list:
    """The owner's box only: nobody else's items reach his desktop."""
    return store.read(character)["people"].get(store.OPERATOR, {}).get("items", [])


def _inbox(character, now):
    rows = _own_items(character)
    ordered = view.ordered(rows, now.date().isoformat())
    return list(filter(None, (_item_line(item, now) for item in ordered)))


def _since(character, now):
    window = digest._Window(now.date(), 2)
    ran = digest._runs(character, window)[1]
    did = [f"did {len(ran)} approved action(s), latest {ran[0]}"] if ran else []
    if count := digest.saved_unasked(character, window):
        did.append(f"saved {count} fact(s) from your words without asking")
    said = [line[line.index("her words:"):] for line in digest._rounds(character, window)[1]]
    return (did + said)[:3]


def _projects(character, now):
    try:
        from modules.projects import view as project_view
        from modules.projects.overview import Overview
    except ImportError:
        return []
    overview = Overview(True, character)
    if overview.nothing():
        return []
    return [f"project {project.name}: {'; '.join(marks)}"
            for project in overview.read() if (marks := project_view.attention(project))]


def _home(character, now):
    state = inner_world_store.saved(character) if inner_world_enabled() else None
    history = state["history"] if state else []
    return [f"simulated home (not real): {history[-1]['label']}"] if history else []


def _finished_goals(character, now):
    goals = get_goal_store(character).list_active(person_id=UNATTENDED, limit=None)
    return [f"goal \"{_short(goal['title'], 60)}\": {said}"
            for goal in goals if (said := controls.ready(goal))]


_NEEDS = (("proposals", _proposals), ("goals", _finished_goals), ("contradictions", _contradictions),
          ("backups", _backup),
          ("the operator stop", _stop), ("the model status", _model))


def _read(parts, character, now) -> list:
    lines = []
    for name, part in parts:
        try:
            lines += part(character, now)
        except Exception as e:  # noqa: BLE001 - one broken record must not hide the others
            lines.append(f"unreadable: {name} ({type(e).__name__})")
    return lines


def _section(title, rows, cap) -> list:
    if not rows:
        return []
    more = [f"  ... and {len(rows) - cap} more"] if len(rows) > cap else []
    return [title, *(f"  {row}" for row in rows[:cap]), *more]


def _bounded(lines) -> list:
    kept, size = [], -1
    for line in lines[:MAX_LINES]:
        line = line[:2] + _short(line[2:])
        size += len(line) + 1
        if size > MAX_CHARS:
            break
        kept.append(line)
    return kept


def build(character: str, now: datetime) -> list:
    needs = _read(_NEEDS, character, now)
    today = _read((("the inbox", _inbox),), character, now)
    since = _read((("what she did", _since),), character, now)
    projects = _read((("projects", _projects),), character, now)
    if not (needs or today or since or projects):
        return [QUIET_DAY]
    home = _read((("her simulated home", _home),), character, now)
    return _bounded(_section("Needs you:", needs, 6) + _section("Today:", today, 6)
                    + _section("Since yesterday:", since, 3) + projects[:2] + home)


def notice(character: str, now: datetime) -> str:
    """What needs him and what is today, short enough to survive being held."""
    rows = _read(_NEEDS, character, now) + _read((("the inbox", _inbox),), character, now)
    text = ""
    for row in rows or ["Nothing needs you and nothing is due today."]:
        longer = f"{text}{_short(row, NOTICE_WIDTH)}\n"
        if len(longer) + len(NOTICE_TAIL) > NOTICE_CHARS:
            break
        text = longer
    return text + NOTICE_TAIL


def _send_briefing(character, settings, now, send) -> None:
    if not settings["at"]:
        return
    for day in (now.date(), now.date() - timedelta(days=1)):
        if day.weekday() in settings["days"] and schedule.in_window(schedule.moment(day, settings["at"]), now):
            schedule.send_once(character, f"brief@{day}", now, send, "Daily briefing",
                               lambda: notice(character, now))


def _send_reminders(character, settings, now, send) -> None:
    if not settings["reminders"]:
        return
    for item in _own_items(character):
        due, at = item["due"], item.get("at", "")
        if item["state"] != "open" or not (due and at):
            continue
        if schedule.in_window(schedule.moment(date.fromisoformat(due), at), now):
            schedule.send_once(character, f"item:{item['id']}@{due}T{at}", now, send, "Reminder",
                               lambda: _short(redact(f"{at} {item['text']}"), NOTICE_CHARS))


def send_due(character: str, now: datetime, send=None) -> None:
    """Everything due at `now`. An operator stop holds it all, unclaimed."""
    if operator_stop.is_stopped():
        return
    send = send or notifications.send_notification
    settings = schedule.load(character)
    _send_briefing(character, settings, now, send)
    _send_reminders(character, settings, now, send)


class Daily:
    """Asks once a minute, off the event loop, whether something is due."""

    def __init__(self, character_id, clock_fn=lambda: time.clock_gettime(time.CLOCK_BOOTTIME)):
        self.character_id = character_id
        self.clock_fn = clock_fn
        self._next = -float("inf")
        self._task = None

    def poll(self) -> None:
        if (self._task is not None and not self._task.done()) or self.clock_fn() < self._next:
            return
        self._next = self.clock_fn() + CHECK_INTERVAL_S
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        try:
            await asyncio.to_thread(send_due, self.character_id, datetime.now())
        except Exception as e:  # noqa: BLE001 - a notice must never break the loop
            logger.warning("Briefing and reminders could not be checked: %s", type(e).__name__)
