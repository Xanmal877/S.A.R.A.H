"""The operator's summary of a day or more, built only from records that already
exist (#97). No model, no history of its own, and reading it writes nothing.
A record that cannot be read is named as unreadable, never counted as zero."""
import os
from collections import Counter
from datetime import date, datetime, timedelta
from functools import partial

from modules import quiet_hours, usage, watchdog
from modules.inner_world import store as inner_world_store
from modules.memory import local_mark, remember
from modules.memory.episodic_memory import _NOT_FORGOTTEN, get_episodic_store
from modules.memory.json_file_store import _read_json, state_root
from modules.memory.semantic_memory import get_semantic_store, source_kind_label
from modules.memory.sqlite_reader import read_rows
from modules.reflection import reasons
from modules.routines import store as routine_store, view as routine_view
from modules.soul.action_proposals.action_proposals import ActionProposalStore, _interrupted
from modules.soul.goals import controls, family, word
from modules.soul.goals import steps
from modules.soul.goals.goals import GoalStore
from modules.soul.identity_state.identity_state import of_someone_else
from modules.soul.reflection_log import reflection_log
from modules.workers import store as worker_store, view as worker_view

MAX_LINES = 5
MAX_DAYS = 366
_WIDTH = 160


class _Window:
    def __init__(self, last: date, days: int):
        self.last, self.days, self.first = last, days, last - timedelta(days=days - 1)

    def __contains__(self, stamp) -> bool:
        try:
            moment = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            return False
        if moment.tzinfo:
            moment = moment.astimezone()
        return self.first <= moment.date() <= self.last

    def title(self) -> str:
        return f"{self.last}" if self.days == 1 else f"{self.first} to {self.last}"


def _short(text) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= _WIDTH else text[:_WIDTH - 3] + "..."


def _when(stamp) -> str:
    return stamp[5:16].replace("T", " ")


def _tally(counts) -> str:
    return ", ".join(f"{count} {name}" for name, count in counts.items()) or "none"


def _journal(character):
    path = reflection_log.ReflectionLogStore(character).storage_path
    return _read_json(path, {"version": reflection_log.REFLECTION_LOG_VERSION, "entries": []})["entries"]


def _rounds_of(character, window):
    return [e for e in _journal(character)
            if e["kind"] == reflection_log.ENTRY_AUTONOMOUS and e["recorded_at"] in window]


def _rounds(character, window):
    entries = _journal(character)
    withdrawn = {e.get("corrects") for e in entries if e["kind"] == reflection_log.ENTRY_CORRECTION}
    rounds = _rounds_of(character, window)
    kept = [e for e in rounds if e["id"] not in withdrawn]
    counts = f"{len(rounds)} distinct conclusion(s) journaled (repeats are not recorded)"
    if len(kept) < len(rounds):
        counts += f", {len(rounds) - len(kept)} of them withdrawn by you"
    if len(entries) >= reflection_log.REFLECTION_LOG_CAP and entries[0]["recorded_at"] in window:
        counts += "; the journal is full, so older ones may be missing"
    return counts, [f"{_when(e['recorded_at'])} her words: {e['content']}" for e in reversed(kept)]


def _reasons(character, window):
    found = reasons.tally(character, window.first, window.last)
    saved, repeated = found.pop(reasons.SAVED, 0), found.pop(reasons.REPEATED, 0)
    return (f"{_tally(found)}; {saved} request(s) saved with nothing to think about; "
            f"{repeated} repeated thought(s) not journaled"), []


def _proposals_of(character):
    store = ActionProposalStore(character)
    entries = list(store._read().values())
    for entry in entries:
        store._expire_if_needed_locked(entry)  # in memory only
    return entries


def _proposals(character, window):
    touched = [e for e in _proposals_of(character)
               if any(stamp in window for stamp in
                      (e.get("created_at"), e.get("outcome_recorded_at"),
                       *(row.get("at") for row in e.get("history") or [])))]
    states = [("interrupted" if _interrupted(e) else e["status"], e) for e in touched]
    lines = [f"{state}: {e['tool']} ({e['id']})" for state, e in reversed(states)]
    return _tally(Counter(state for state, _ in states)), lines


def _verdict(entry) -> str:
    if entry["status"] == "failed":
        return "failed"
    found = entry.get("verification")
    return found if found in ("confirmed", "contradicted") else "unchecked"


def _runs(character, window):
    ran = [e for e in _proposals_of(character) if e.get("outcome_recorded_at") in window]
    found = Counter(map(_verdict, ran))
    counts = ", ".join(f"{found[name]} {name}" for name in ("confirmed", "contradicted", "unchecked", "failed"))
    return counts, [f"{_verdict(e)}: {e['tool']} ({e['id']})" for e in reversed(ran)]


def _refused(character, window):
    refused = Counter(name for e in _rounds_of(character, window) for name in e.get("refused") or [])
    return (f"{sum(refused.values())} in journaled rounds",
            [f"{name}: {count}" for name, count in refused.most_common()])


def _new_rows(store, table, stamp, wanted, character, window):
    rows = read_rows(store.storage_path,
                     f"SELECT * FROM {table} WHERE character_id = ? AND {wanted} ORDER BY {stamp} DESC",
                     [character], strict=True)
    return [dict(row) for row in rows if row[stamp] in window and not of_someone_else(row["person_id"])]


def _by_source(rows) -> str:
    return _tally(Counter(source_kind_label(row.get("source_kind")) for row in rows))


def saved_unasked(character, window) -> int:
    """How many facts were saved from his words without asking (#125)."""
    rows = _new_rows(get_semantic_store(character), "facts", "created_at", "status != 'forgotten'",
                     character, window)
    return sum(row["source_note"] == remember.MARK for row in rows)


def _facts(character, window):
    rows = _new_rows(get_semantic_store(character), "facts", "created_at", "status != 'forgotten'",
                     character, window)
    counts = _by_source(rows)
    if saved := sum(row["source_note"] == remember.MARK for row in rows):
        counts += f"; {saved} saved from your words without asking"
    return counts, [f"{r['topic']}: {r['value']} [{source_kind_label(r.get('source_kind'))}]{local_mark.label(r)}"
                    for r in rows]


def _episodes(character, window):
    rows = _new_rows(get_episodic_store(character), "episodes", "recorded_at", _NOT_FORGOTTEN,
                     character, window)
    # The memory of an action is its proposal once more, which has its own section.
    rows = [r for r in rows if r["source"] != "action_proposals" or r["goal_id"]]  # as NOT_ACTION_ONLY
    return _by_source(rows), [f"{r['kind']}: {r['content']} [{source_kind_label(r.get('source_kind'))}]{local_mark.label(r)}"
                              for r in rows]


def _goals(character, window):
    goals = [g for g in GoalStore(character)._load().values() if not of_someone_else(g.get("person_id"))]
    opened = [f"opened: {g['title']}{local_mark.label(g)}" for g in goals if g.get("created_at") in window]
    closed = [f"{row['new']}: {g['title']}{local_mark.label(g)}" for g in goals for row in g.get("history") or []
              if row.get("field") == "status" and row.get("new") in ("completed", "abandoned")
              and row.get("at") in window]
    refused = [f"her answer to {g['title']}{local_mark.label(g)}: {said}" for g in goals
               if g["status"] not in ("completed", "abandoned") and (said := word.label(g))]
    return f"{len(opened)} opened, {len(closed)} closed", closed + opened + refused


def _model_use(character, window):
    """Requests are counted here; tokens are only what the server reported. All characters share them."""
    saved = usage._load(state_root() / usage.FILE)
    if saved is None:
        raise ValueError("usage")
    spent = {}
    for day, rows in usage._clean(saved)["days"].items():
        if day in window:
            for key, row in rows.items():
                total = spent.setdefault(key.rsplit("|", 1)[-1], Counter())
                total.update({name: row[name] for name in ("requests", "input_tokens", "output_tokens")})
    counts = (f"{sum(total['requests'] for total in spent.values())} request(s), all characters; "
              "tokens as the server reported them")
    if window.first < date.today() - timedelta(days=usage.KEEP_DAYS - 1):
        counts += f" (only {usage.KEEP_DAYS} days are kept)"
    return counts, [f"{name}: {total['requests']} request(s), {total['input_tokens']} tokens in, "
                    f"{total['output_tokens']} out" for name, total in sorted(spent.items())]


def _step_waits(step, finished):
    if step["state"] in steps.FINISHED:
        return None
    if step.get("proposed"):
        return "you to accept it"
    if step["failures"] >= steps.MAX_FAILURES:
        return f"you, after {step['failures']} failures: {step['reason']}"
    after = [str(number) for number in step["after"] if number not in finished]
    if after:
        return f"step {' and '.join(after)}"
    return "you to tick it" if step["check"] == steps.OWNER else None


def _waiting(goal) -> list:
    mine = goal.get("steps") or []
    finished = {step["id"] for step in mine if step["state"] in steps.FINISHED}
    label = local_mark.label(goal)
    found = []
    if goal["status"] == "blocked":
        found.append(("goal", f"{goal['title']}: waits for {'; '.join(goal['blockers']) or 'no reason given'}{label}"))
    elif goal["status"] == "awaiting_approval":
        found.append(("goal", f"{goal['title']}: waits for your approval{label}"))
    elif goal.get("parts") and not goal["parts"]["open"] and goal.get("origin") != "self":
        found.append(("goal", f"{goal['title']}: {family.progress(goal)}{label}"))
    elif said := controls.ready(goal):
        found.append(("goal", f"{goal['title']}: {said}{label}"))
    for step in mine:
        if why := _step_waits(step, finished):
            found.append(("step", f"{goal['title']}, step {step['id']} {step['text']}: waits for {why}{label}"))
    return found


def _blocked(character, window):
    """As things stand now: a goal keeps no record of what it waited for on another day."""
    goals = family.seen_all(GoalStore(character)._load())
    live = [g for g in goals.values() if g["status"] not in ("completed", "abandoned")
            and not of_someone_else(g.get("person_id"))]
    found = [row for goal in live for row in _waiting(goal)]
    kinds = Counter(kind for kind, _ in found)
    return (f"{kinds['goal']} goal(s), {kinds['step']} step(s), as of now",
            [f"{kind}: {text}" for kind, text in found])


def _personality(history_of, character, window):
    rows = [r for r in history_of(character) if r["trait"] is not None and r["at"] in window]
    lines = [f"{r['trait']} {r['delta']:+.2f}: {r['why']}{' (undone by you)' if r['undone'] else ''}"
             for r in reversed(rows)]
    return f"{len(rows)} shift(s), {sum(r['undone'] for r in rows)} undone", lines


def _home(character, window):
    state = inner_world_store.saved(character)
    if state is None:
        return "nothing recorded", []
    if window.last < date.today():
        return "her home keeps its own clock, not dates, so a past day cannot be shown", []
    since = state["world_seconds"] - window.days * 86400
    done = [r for r in state["history"] if r["at"] >= since]
    counts = (f"{len(done)} simulated action(s) in the last {window.days * 24} h she lived there "
              "(its own clock, not calendar days)")
    return counts, [f"simulated: {r['label']}{'' if r['succeeded'] else ' (did not work)'}"
                    for r in reversed(done)]


def _held_back(character, window):
    path = os.path.expanduser(watchdog.DEFAULT_HEARTBEAT_PATH)
    if character != "sarah" or not os.path.lexists(path):
        return "not recorded (no heartbeat from the daemon)", []
    record = watchdog.heartbeat_snapshot(path)
    if record is None:
        raise ValueError("heartbeat")
    days = {day: count for day, count in record.get("quiet_held_back", {}).items() if day in window}
    return (f"{sum(days.values())} counted by the last daemon run (a restart starts the count again)",
            [f"{day}: {count}" for day, count in sorted(days.items(), reverse=True)])


def _focus_mode(character, window) -> tuple:
    return (quiet_hours.quiet() if quiet_hours.mode() else "none on"), []


_PARTS = (
    ("rounds", _rounds),
    ("rounds by reason", _reasons),
    ("proposals", _proposals),
    ("approved runs", _runs),
    ("refused tools", _refused),
    ("new facts", _facts),
    ("new episodes", _episodes),
    ("goals", _goals),
    ("blocked", _blocked),
    ("model use", _model_use),
    ("simulated home (not real)", _home),
    ("rounds held back by quiet time", _held_back),
    ("focus mode now", _focus_mode),
)


def _routines(character, window):
    """Only what has something to say: a comparison that held is left out."""
    ran = sorted(((run["at"], row["name"], run) for row in routine_store.load(character)["routines"]
                  for run in row["runs"] if run["at"] in window and not run["quiet"]),
                 key=lambda found: found[0], reverse=True)
    return (_tally(Counter(run["outcome"] for _, _, run in ran)),
            [f"{name}: {routine_view.run_line(run)}" for _, name, run in ran])


def _jobs(character, window):
    """Those that ended in the window, and those still going."""
    found = [job for job in worker_store.jobs() if job["state"] in worker_store.LIVE
             or datetime.fromtimestamp(job["ended"] or job["created"]).isoformat() in window]
    return _tally(Counter(job["state"] for job in found)), [worker_view.line(job) for job in found]


def _part(name, read, character, window) -> list:
    try:
        counts, lines = read(character, window)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
        return [f"{name}: unreadable ({type(e).__name__})"]
    shown = [f"  {_short(line)}" for line in lines[:MAX_LINES]]
    if len(lines) > MAX_LINES:
        shown.append(f"  ... and {len(lines) - MAX_LINES} more")
    return [f"{name}: {counts}", *shown]


def build(character: str, shift_history, day: date = None, days: int = 1) -> str:
    """`shift_history(character)` reads her personality changes; only operator code may."""
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"a digest covers 1 to {MAX_DAYS} days")
    window = _Window(day or date.today(), days)
    lines = [f"Digest for {character}, {window.title()}"]
    routines = (("routines", _routines),) if routine_store.exists(character) else ()
    jobs = ((("jobs", _jobs),) if character == "sarah" and worker_store.root().is_dir() else ())
    for name, read in (*_PARTS, *routines, *jobs, ("personality", partial(_personality, shift_history))):
        lines += _part(name, read, character, window)
    return "\n".join(lines)
