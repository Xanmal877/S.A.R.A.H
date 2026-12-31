#!/usr/bin/env python3
"""Run her simulated home for N days from a seed and judge it against docs/long-run-protocol.md:
long_run.py [--days 180] [--seed 7]. Same seed, same report. Exit status 1 when a limit fails.

It runs in a state directory of its own that is removed afterwards, and queries no model."""
import argparse
from collections import Counter
from datetime import datetime, timedelta
import functools
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.inner_world import experience, store  # noqa: E402
from modules.inner_world.home import load_home  # noqa: E402
from modules.inner_world.life import InnerLife  # noqa: E402
from modules.soul import personality_growth as growth  # noqa: E402
from modules.soul.mental_state.mental_state import MentalState  # noqa: E402

# Her starting traits, as agents/sarah.py sets them.
TRAITS = {"energy": 70, "mind": 90, "nature": 60, "tactics": 30, "identity": 80}
STEP_S = 60
WEEK_S = 7 * 86400
START = datetime(2027, 1, 1)
# name, unit, lowest, highest, days needed before it is judged
LIMITS = (
    ("new things in the poorest week", "", 5, None, 7),
    ("new things in the richest week", "", None, 45, 7),
    ("repeated history lines", "%", None, 96, 28),
    ("largest trait drift", "", None, 3.5, 1),
    ("actions used", "%", 100, None, 28),
    ("share of the most frequent action", "%", None, 25, 28),
    ("idle share", "%", 45, 70, 7),
    ("surprises", "%", 1, 8, 28),
)


def things(row) -> list:
    """What a history row holds: what she did and saw, and separately what a story added."""
    story = row.get("story", "")
    base = row["noticed"].removesuffix(" " + story) if story else row["noticed"]
    plain = re.sub(r"\d+", "#", base.split(" That surprised")[0])
    return [(row["action"], text) for text in (plain, story) if text]


class Diary:
    """Counts what one run did, and shapes her as the daemon would."""

    def __init__(self, days):
        self.seen, self.lines, self.weeks = set(), set(), [0] * (days // 7)
        self.done, self.rows, self.surprises = Counter(), 0, 0
        self.midnight = START.astimezone()
        self.life = None

    def finished(self, action, outcome):
        row = self.life.state["history"][-1]
        week = int(row["at"] // WEEK_S)
        fresh = [thing for thing in things(row) if thing not in self.seen]
        self.seen.update(fresh)
        if week < len(self.weeks):
            self.weeks[week] += len(fresh)
        self.lines.add((row["action"], re.sub(r"\d+", "#", row["noticed"])))
        self.done[row["action"]] += 1
        self.rows += 1
        self.surprises += row["surprise"] > experience.SURPRISE
        if outcome["succeeded"] and action.get("shapes"):
            growth.experience("sarah", action["shapes"], "long run", f"home:{action['id']}",
                              now=self.midnight + timedelta(seconds=row["at"]))


def _her_mind():
    mind = MentalState()
    for name, value in TRAITS.items():
        setattr(mind.mbti, name, value)
    mind.startup(False, {})
    return mind


def live(seed, days):
    """(diary, idle share, number of actions her home offers), in the current state directory."""
    home, mind, diary = load_home(), _her_mind(), Diary(days)
    home["world"].path_to = functools.cache(home["world"].path_to)  # the walls never move
    state = store.initial_state(home)
    state["seed"] = seed
    diary.life = InnerLife(home, state, on_outcome=diary.finished)
    idle, ticks = 0, days * 86400 // STEP_S
    for _ in range(ticks):
        mind.tick(STEP_S * 0.1)
        diary.life.tick(STEP_S, mind)
        idle += state["activity"] is None
    return diary, idle / ticks, len(home["actions"])


def measure(seed, days) -> dict:
    before = os.environ.get("SARAH_STATE_DIR")
    with tempfile.TemporaryDirectory() as root:
        os.environ["SARAH_STATE_DIR"] = root
        try:
            diary, idle, offered = live(seed, days)
            drift = growth.read("sarah")["shifts"]
        finally:
            os.environ.pop("SARAH_STATE_DIR")
            if before is not None:
                os.environ["SARAH_STATE_DIR"] = before
    rows = max(diary.rows, 1)
    top = diary.done.most_common(1)[0][1] if diary.done else 0
    return {
        "new things in the poorest week": min(diary.weeks, default=0),
        "new things in the richest week": max(diary.weeks, default=0),
        "repeated history lines": 100 * (rows - len(diary.lines)) / rows,
        "largest trait drift": max(map(abs, drift.values()), default=0.0),
        "actions used": 100 * len(diary.done) / offered,
        "share of the most frequent action": 100 * top / rows,
        "idle share": 100 * idle,
        "surprises": 100 * diary.surprises / rows,
        "weeks": diary.weeks, "drift": drift, "done": diary.rows, "offered": offered,
        "used": len(diary.done), "surprised": diary.surprises,
    }


def verdict(limit, value, days) -> str:
    _, _, low, high, needed = limit
    if days < needed:
        return f"not judged under {needed} days"
    return "pass" if (low is None or value >= low) and (high is None or value <= high) else "FAIL"


def _bounds(limit) -> str:
    _, unit, low, high, _ = limit
    parts = [f"{word} {value:g}{unit}" for word, value in (("at least", low), ("at most", high))
             if value is not None]
    return ", ".join(parts)


def report(seed, days) -> tuple:
    """(the report's text, whether every judged limit passed)."""
    found = measure(seed, days)
    lines = [f"long run: {days} simulated days, seed {seed}",
             f"actions finished: {found['done']}; {found['used']} of {found['offered']} actions used; "
             f"surprises: {found['surprised']}",
             "new things per week: " + (" ".join(map(str, found["weeks"])) or "no full week"),
             "trait drift: " + (", ".join(f"{name} {value:+.2f}" for name, value
                                          in sorted(found["drift"].items())) or "none")]
    passed = True
    for limit in LIMITS:
        name, unit = limit[:2]
        result = verdict(limit, found[name], days)
        passed &= result != "FAIL"
        lines.append(f"{name}: {found[name]:.2f}{unit} ({_bounds(limit)}) {result}")
    lines.append(f"result: {'PASS' if passed else 'FAIL'}")
    return "\n".join(lines) + "\n", passed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    if args.days < 1:
        parser.error("--days must be at least 1")
    text, passed = report(args.seed, args.days)
    sys.stdout.write(text)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
