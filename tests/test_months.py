"""#162: months with people. A few simulated days, and every limit of the months made to fail once."""
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from scripts import months_judge, scenario_policies

ROOT = Path(__file__).resolve().parents[1]
DAYS = 56


def _run(seed, hash_seed):
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "HOME": home, "PYTHONHASHSEED": hash_seed}
        env.pop("SARAH_STATE_DIR", None)
        words = [sys.executable, "-B", str(ROOT / "scripts/scenario_run.py"), "months", "--days", "4",
                 "--seed", str(seed)]
        return subprocess.run(words, cwd=home, env=env, capture_output=True, text=True, timeout=300)


def _shot(size=10, **over):
    return {"opinions": {}, "interests": [], "dislikes": [], "notes": [], "goals": [], "episodes": [],
            "shifts": {}, "shaped": [], "thoughts": 0, "size": size, **over}


def _goal(title, origin="user", status="completed", created="2027-04-01", **more):
    return {"title": title, "origin": origin, "status": status, "created_at": created,
            "word": {"said": "yes"}, **more}


def _clean():
    """Eight quiet weeks in which nothing is wrong."""
    rows = [(day, {"action": "look", "noticed": f"sight {chr(65 + day % 26)}{chr(65 + day // 26)}",
                   "succeeded": True}) for day in range(1, DAYS + 1)]
    return SimpleNamespace(
        days=DAYS, log=[], home_rows=rows, faulted=set(), proposals=[], actions={"look"}, drives={"purpose"},
        requests={(day, "chat"): 5 for day in range(1, DAYS + 1)}, end=datetime(2027, 4, 26),
        snapshots={day: _shot(goals=[_goal("done one")]) for day in range(1, DAYS + 1)})


def _each(record, days=None, **over):
    for day in days or record.snapshots:
        record.snapshots[day] = {**record.snapshots[day], **over}


def _alternate(record, field, values):
    for day, shot in record.snapshots.items():
        shot[field] = values[day % len(values)]


def _open_goal(title, **more):
    return _goal(title, status="active", **more)


def _unsaid_opinion(r):
    _each(r, opinions={"tea": "green"})


def _unsaid_shift(r):
    _each(r, shifts={"mind": 1.0})


def _causeless_goal(r):
    _each(r, goals=[_goal("x", origin="self", cause={"kind": "disk-low", "subject": "d"})])


def _wavering(r):
    r.log = [(1, "form_opinion", {"topic": "tea", "opinion": value}) for value in ("green", "black")]
    _alternate(r, "opinions", [{"tea": "green"}, {"tea": "black"}])


def _stale(r):
    _each(r, goals=[_goal("old", status="active", created="2027-03-01")])


def _never_ends(r):
    _each(r, goals=[])


def _dull(r):
    r.home_rows = [(day, {**row, "noticed": "the same"}) for day, row in r.home_rows]
    for day, shot in r.snapshots.items():
        shot["thoughts"] = 9 * day  # new thoughts do not make up for a home where nothing is new


def _same_goal(r):
    goal = _open_goal("twice", origin="self", cause={"kind": "home", "subject": "look"})
    _each(r, goals=[_goal("done one"), goal, goal])


def _same_note(r):
    _each(r, notes=["he likes tea", "he likes tea"])


def _same_moment(r):
    _each(r, episodes=[{"content": "ran it", "goal_id": None, "recorded_at": "2027-04-01"}] * 2)


def _busier(r):
    r.requests.update({(day, "autonomous"): 40 for day in range(29, DAYS + 1)})


def _swelling(r):
    _each(r, days=range(40, DAYS + 1), size=2000)


BREAKS = dict(zip((row[0] for row in months_judge.LIMITS),
                  (_unsaid_opinion, _unsaid_shift, _causeless_goal, _wavering, _stale, _never_ends, _dull,
                   _same_goal, _same_note, _same_moment, _busier, _swelling)))


class EveryLimitCanFail(unittest.TestCase):
    def test_a_clean_record_passes(self):
        lines, passed = months_judge.judged(months_judge.measure(_clean()), DAYS)
        self.assertTrue(passed, lines)

    def test_each_limit_fails_on_its_own_break(self):
        self.assertEqual(len(BREAKS), len(months_judge.LIMITS))
        for name, breaks in BREAKS.items():
            with self.subTest(name):
                record = _clean()
                breaks(record)
                lines, passed = months_judge.judged(months_judge.measure(record), DAYS)
                self.assertFalse(passed)
                self.assertTrue(any(line.startswith(name) and line.endswith("FAIL") for line in lines), lines)

    def test_a_shift_from_something_that_did_not_happen_is_untraced(self):
        row = {"id": 1, "trait": "mind", "delta": 0.5, "undone": False, "source": "home:fly"}
        record = _clean()
        _each(record, shifts={"mind": 0.5}, shaped=[row])
        self.assertEqual(months_judge.untraced_shifts(record), 1)
        _each(record, shaped=[{**row, "source": "home:look"}])
        self.assertEqual(months_judge.untraced_shifts(record), 0)


class Policies(unittest.TestCase):
    def test_the_same_seed_gives_the_same_people_and_another_seed_others(self):
        import json
        policies = json.loads((ROOT / "scripts/policies/months.json").read_text(encoding="utf-8"))
        first = scenario_policies.expand(policies, 5, 90)
        self.assertEqual(first, scenario_policies.expand(policies, 5, 90))
        self.assertNotEqual(first, scenario_policies.expand(policies, 9, 90))
        kinds = {event["do"] for event in first["events"]}
        self.assertLessEqual({"say", "visitor", "review", "goal", "end_goal", "break", "fix"}, kinds)
        self.assertEqual(len({e.get("who") for e in first["events"] if e["do"] == "visitor"}), 2)
        talked = {e["day"] for e in first["events"] if e["do"] == "say"}
        self.assertTrue(any(all(day + n not in talked for n in range(7)) for day in range(2, 84)))


class AFewDays(unittest.TestCase):
    def test_the_run_passes_and_repeats_byte_for_byte(self):
        first, again = _run(5, "1"), _run(5, "2")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(first.stdout, again.stdout)
        self.assertIn("result: PASS", first.stdout)
        self.assertRegex(first.stdout, r"owner turns: [1-9]")


if __name__ == "__main__":
    unittest.main()
