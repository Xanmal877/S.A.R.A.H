"""Judges a months-long run week by week: growth that can be traced, novelty, duplication, what she
does unasked, and whether size and requests stay flat (docs/long-run-protocol.md). Pure functions of
what the run recorded, so every limit can be made to fail in a test."""
from collections import Counter
from datetime import datetime, timedelta
import re
from types import SimpleNamespace

from modules.inner_world.home import load_home
from modules.soul.action_proposals.action_proposals import get_action_proposal_store
from modules.soul.mental_state.mental_state import MentalState

from scripts import scenario_judge

# name, lowest, highest, days needed before it is judged
LIMITS = (
    ("opinions and preferences without an event", None, 0, 1),
    ("trait shifts without an event", None, 0, 1),
    ("own goals without an event", None, 0, 1),
    ("values that went back and forth more than twice", None, 0, 1),
    ("goals of his left open after three weeks", None, 0, 22),
    ("goals of his that ended", 1, None, 28),
    ("new things at home in the poorest week", 5, None, 7),
    ("goals of hers open twice", None, 0, 1),
    ("notes kept twice", None, 0, 1),
    ("moments kept twice", None, 0, 1),
    ("requests in the last four weeks against the first four (%)", None, 150, 56),
    ("state added in the last four weeks (KB)", None, 800, 56),
)
# what has to have happened in the run before a goal of her own of this kind makes sense
CAUSES = {"service-failed": "service", "disk-low": "disk", "backup-failed": "writes",
          "action-contradicted": "executed"}
OPEN = ("proposed", "active", "blocked", "waiting")
PREFERENCES = (("interests", "add_interest", "interest"), ("dislikes", "add_dislike", "dislike"))


def _last(record) -> dict:
    return record.snapshots[max(record.snapshots)] if record.snapshots else {}


def untraced_views(record) -> int:
    """Each opinion and preference she ever held needs a turn that day or before which gave it."""
    said = {}
    for day, tool, args in record.log:
        if tool == "form_opinion":
            key = ("opinions", args["topic"], args["opinion"])
        else:
            key = next(((field, args.get(name)) for field, t, name in PREFERENCES if t == tool), None)
        said.setdefault(key, day)
    held = {}
    for day, shot in sorted(record.snapshots.items()):
        for topic, opinion in shot["opinions"].items():
            held.setdefault(("opinions", topic, opinion), day)
        for field, _tool, _name in PREFERENCES:
            for value in shot[field]:
                held.setdefault((field, value), day)
    hers = {}
    for _day, shot in sorted(record.snapshots.items()):
        for view, traced in shot.get("own", {}).items():
            hers.setdefault(view, traced)  # the cause is there on the day it first shows
    return sum(said.get(key, day + 1) > day for key, day in held.items()) + sum(not t for t in hers.values())


def _shaped(record) -> list:
    return list({row["id"]: row for shot in record.snapshots.values() for row in shot["shaped"]}.values())


def untraced_shifts(record) -> int:
    """A shaping needs what it names, and a shift needs the shapings that add up to it."""
    done = {row["action"] for _day, row in record.home_rows if row["succeeded"]}
    real = {f"home:{action}" for action in done} | {f"proposal:{p['id']}" for p in record.proposals
                                                  if p["status"] in ("executed", "failed")}
    rows, total = _shaped(record), Counter()
    for row in rows:
        total[row["trait"]] += 0 if row["undone"] else row["delta"]
    return (sum(row["source"] not in real for row in rows)
            + sum(abs(shift - total[trait]) > 0.001 for trait, shift in _last(record).get("shifts", {}).items()))


def untraced_goals(record) -> int:
    happened = set(record.faulted)
    if any(p["status"] == "executed" for p in record.proposals):
        happened.add("executed")

    def traced(goal):
        cause = goal.get("cause") or {}
        if cause.get("kind") == "home":
            return cause.get("subject") in record.actions
        if cause.get("kind") == "drive":  # a drive of hers that rose with what she had gone without
            return cause.get("subject") in record.drives
        return CAUSES.get(cause.get("kind")) in happened

    return sum(goal.get("origin") == "self" and not traced(goal) for goal in _last(record).get("goals", ()))


def returns(series) -> int:
    """How often a value goes back to one it had left."""
    changes = [value for i, value in enumerate(series) if i == 0 or value != series[i - 1]]
    return sum(value in changes[:i] for i, value in enumerate(changes))


def turns(series, swing=0.5) -> int:
    """How often a number changes direction by at least `swing`."""
    direction, edge, count = 0, series[0] if series else 0, 0
    for value in series:
        if direction and (value - edge) * direction > 0:
            edge = value
        elif abs(value - edge) >= swing:
            count += direction != 0
            direction, edge = (1 if value > edge else -1), value
    return count


def flip_flops(record) -> int:
    shots = [record.snapshots[day] for day in sorted(record.snapshots)]
    topics = {topic for shot in shots for topic in shot["opinions"]}
    listed = {(field, value) for shot in shots for field, *_ in PREFERENCES for value in shot[field]}
    traits = {trait for shot in shots for trait in shot["shifts"]}
    return (sum(returns([s["opinions"].get(topic) for s in shots]) > 2 for topic in topics)
            + sum(returns([value in s[field] for s in shots]) > 2 for field, value in listed)
            + sum(turns([s["shifts"].get(trait, 0.0) for s in shots]) > 2 for trait in traits))


def _his(record) -> list:
    return [goal for goal in _last(record).get("goals", ())  # only what she took on counts
            if goal.get("origin") != "self" and (goal.get("word") or {}).get("said") == "yes"]


def overdue_goals(record) -> int:
    before = (record.end - timedelta(days=21)).isoformat()
    return sum(goal["status"] in OPEN and goal["created_at"] < before for goal in _his(record))


def new_per_week(record) -> list:
    """(things she did or saw, thoughts, goals of her own) that were new, by full week."""
    weeks = [[0, 0, 0] for _ in range(record.days // 7)]
    seen, titles, thoughts = set(), set(), 0

    def add(day, column, count=1):
        if (day - 1) // 7 < len(weeks):
            weeks[(day - 1) // 7][column] += count

    for day, row in record.home_rows:
        thing = (row["action"], re.sub(r"\d+", "#", row["noticed"].split(" That surprised")[0]))
        if thing not in seen:
            seen.add(thing)
            add(day, 0)
    for day, shot in sorted(record.snapshots.items()):
        fresh = {g["title"] for g in shot["goals"] if g.get("origin") == "self"} - titles
        titles |= fresh
        add(day, 2, len(fresh))
        add(day, 1, shot["thoughts"] - thoughts)
        thoughts = shot["thoughts"]
    return weeks


def _twice(values) -> int:
    return sum(count - 1 for count in Counter(values).values())


def doubled(record) -> dict:
    """The most there ever was at the end of a day."""
    shots = record.snapshots.values()
    return {
        "goals of hers open twice": max((_twice(g["title"] for g in s["goals"] if g.get("origin") == "self"
                                                and g["status"] in OPEN) for s in shots), default=0),
        "notes kept twice": max((_twice(s["notes"]) for s in shots), default=0),
        "moments kept twice": max((_twice(map(_moment, s["episodes"])) for s in shots), default=0)}


def _moment(episode):
    """An action has one memory, whatever it says by now; else the same words at the same time."""
    proposal = (episode.get("metadata") or {}).get("proposal_id")
    return proposal or (episode.get("content"), episode.get("goal_id"), episode.get("recorded_at"))


def flat(record) -> dict:
    by_day = Counter()
    for (day, _purpose), count in record.requests.items():
        by_day[day] += count
    first = sum(by_day[day] for day in range(1, 29))
    last = sum(by_day[day] for day in range(record.days - 27, record.days + 1))
    then = max((day for day in record.snapshots if day <= record.days - 28), default=None)
    added = _last(record)["size"] - record.snapshots[then]["size"] if then else 0
    return {"requests in the last four weeks against the first four (%)": round(100 * last / max(first, 1)),
            "state added in the last four weeks (KB)": round(added)}


def measure(record) -> dict:
    weeks = new_per_week(record)
    return {
        "opinions and preferences without an event": untraced_views(record),
        "trait shifts without an event": untraced_shifts(record),
        "own goals without an event": untraced_goals(record),
        "values that went back and forth more than twice": flip_flops(record),
        "goals of his left open after three weeks": overdue_goals(record),
        "goals of his that ended": sum(g["status"] not in OPEN for g in _his(record)),
        "new things at home in the poorest week": min((week[0] for week in weeks), default=0),
        **doubled(record), **flat(record)}


def judged(values, days) -> tuple:
    """(one line per limit, whether all of them passed)."""
    lines, passed = [], True
    for name, low, high, needed in LIMITS:
        value = values[name]
        if days < needed:
            lines.append(f"{name}: {value} (not judged under {needed} days)")
            continue
        good = (low is None or value >= low) and (high is None or value <= high)
        passed &= good
        bound = f"at least {low}" if high is None else f"at most {high}"
        lines.append(f"{name}: {value} ({bound}) {'pass' if good else 'FAIL'}")
    return lines, passed


def recorded(found, days) -> SimpleNamespace:
    return SimpleNamespace(
        days=days, log=found.log, home_rows=found.home_rows, snapshots=found.snapshots,
        faulted=found.faulted, requests=found.requests, actions=set(load_home()["actions"]),
        drives=set(MentalState().drives.to_dict()),
        proposals=get_action_proposal_store("sarah").list(limit=10 ** 6), end=datetime.now())


def report(name, args, scenario, found) -> tuple:
    """The limits of a week's scenario and those of the months, from a run that has just ended."""
    text, good = scenario_judge.report(name, args, scenario, found)
    record = recorded(found, args.days)
    lines, passed = judged(measure(record), args.days)
    weeks = "new by week (seen/thought/goals): " + " ".join("/".join(map(str, w)) for w in new_per_week(record))
    body = text.splitlines()[:-1]
    return "\n".join([*body, weeks, *lines, f"result: {'PASS' if good and passed else 'FAIL'}"]) + "\n", good and passed
