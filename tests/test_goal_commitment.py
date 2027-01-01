"""Commitment, operator controls and checkpoints for goals (#94)."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from unittest.mock import patch

import sarah_ctl
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import _clear_goal_store_cache, commitment, controls, get_goal_store, rounds

NOW = datetime(2027, 1, 4, 9, 0)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.store = get_goal_store("sarah")

    def add(self, title, **kwargs):
        return self.store.create_goal(title, **kwargs)

    def choose(self, hours=0):
        return commitment.choose_goal("sarah", now=NOW + timedelta(hours=hours))

    def chosen(self, hours=0):
        selected = self.choose(hours)["selected"]
        return selected and selected["goal_id"]

    def finish(self, decision, **kwargs):
        rounds.finish_round("sarah", decision, **{"response": "seen", "ran": [],
                                                  "succeeded": [], **kwargs})


class CommitmentTests(Case):
    def test_stays_on_the_current_goal_when_an_equal_one_is_newer(self):
        first = self.add("first")
        self.assertEqual(self.chosen(), first)
        self.add("second")
        decision = self.choose()
        self.assertEqual(decision["selected"]["goal_id"], first)
        self.assertIn("staying", decision["reason"])

    def test_a_higher_priority_takes_over(self):
        low = self.add("low", priority=2)
        self.assertEqual(self.chosen(), low)
        high = self.add("high", priority=4)
        self.assertEqual(self.chosen(), high)
        self.add("active", priority=1, status="active")  # she said yes to all three: begun is no rank (#184)
        self.assertEqual(self.chosen(), high)

    def test_blocked_paused_or_ended_goal_is_left(self):
        for end in (lambda g: self.store.mark_blocked(g, "no"),
                    lambda g: self.store.set_fields(g, paused=True),
                    self.store.complete_goal):
            current = self.add("current", priority=5, rationale=str(end))
            self.assertEqual(self.chosen(), current)
            end(current)
            self.assertNotEqual(self.chosen(), current)

    def test_six_rounds_then_six_hours_rest(self):
        first, second = self.add("first", priority=4), self.add("second", priority=2)
        self.assertEqual([self.chosen() for _ in range(6)], [first] * 6)
        self.assertEqual(self.chosen(), second)
        self.assertEqual(self.chosen(5), second)
        self.assertEqual(self.chosen(7), first)

    def test_a_lone_goal_does_not_rest(self):
        only = self.add("only")
        self.assertEqual([self.chosen() for _ in range(9)], [only] * 9)

    def test_due_goal_goes_first_among_equals_and_overdue_is_marked_not_dropped(self):
        self.add("plain")
        late = self.add("late", deadline="2000-01-01T00:00:00")
        decision = self.choose()
        self.assertEqual(decision["selected"]["goal_id"], late)
        self.assertIn("overdue", decision["reason"])
        self.assertEqual(self.store.get_goal(late)["status"], "proposed")
        self.assertIn("OVERDUE", "\n".join(controls.listing("sarah")))

    def test_deadline_does_not_beat_priority_and_far_ones_do_not_count(self):
        self.add("far", deadline=(NOW + timedelta(days=3)).isoformat())
        high = self.add("high", priority=4)
        self.add("due", deadline=(NOW + timedelta(hours=2)).isoformat())
        self.assertEqual(self.chosen(), high)

    def test_his_goal_arriving_midway_does_not_displace_her_own(self):
        own = self.add("own", origin="self", priority=1, status="active")
        self.store.set_fields(own, question={"unknown": "why", "rounds": 3, "requests": 9})
        self.assertEqual(self.chosen(), own)
        self.add("asked for", priority=1)
        self.assertEqual(self.chosen(), own)

    def test_restart_in_the_middle_keeps_count_and_goal(self):
        first, second = self.add("first", priority=4), self.add("second", priority=2)
        for _ in range(4):
            self.finish(self.choose())
        _clear_goal_store_cache()
        self.store = get_goal_store("sarah")
        self.assertEqual([self.chosen() for _ in range(3)], [first, first, second])
        self.assertEqual(self.store.get_goal(first)["checkpoint"]["rounds"], 4)


class ControlTests(Case):
    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "goals", *args]), \
                redirect_stdout(out), redirect_stderr(out):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def test_focus_goes_first_until_unfocus_or_end(self):
        low, high = self.add("low", priority=1), self.add("high", priority=5)
        self.assertEqual(self.ctl("focus", low)[0], 0)
        self.assertEqual([self.chosen() for _ in range(8)], [low] * 8)
        self.ctl("unfocus")
        self.assertEqual(self.chosen(), high)
        self.ctl("focus", low)
        self.store.complete_goal(low)
        self.chosen()
        self.assertEqual(commitment.read_state("sarah")["focus"], "")

    def test_pause_resume_drop_and_list(self):
        gid = self.add("job")
        self.ctl("pause", gid)
        self.assertIsNone(self.chosen())
        self.assertIn("PAUSED", self.ctl()[1])
        self.ctl("resume", gid)
        self.assertEqual(self.chosen(), gid)
        self.assertEqual(self.ctl("drop", gid, "--reason", "not needed")[0], 0)
        self.assertIn("not needed", self.store.get_goal(gid)["blockers"])
        self.assertIn("No open goals.", self.ctl("list")[1])
        self.assertEqual(self.ctl("pause", gid)[0], 1)

    def test_focus_refuses_a_persons_goal(self):
        gid = self.add("theirs", person_id="discord:1")
        self.assertEqual(self.ctl("focus", gid)[0], 1)

    def test_interrupted_round_records_and_finishes_nothing(self):
        for action in ("pause", "drop", "pause-resume", "focus"):
            with self.subTest(action=action):
                gid = self.add(action, origin="self", template="failed-services",
                               status="active")
                decision = commitment.choose_goal("sarah")
                self.assertEqual(decision["selected"]["goal_id"], gid)
                if action == "focus":
                    controls.apply("sarah", "focus", self.add("other", priority=1))
                else:
                    controls.apply("sarah", action.split("-")[0], gid, "why")
                if action == "pause-resume":
                    controls.apply("sarah", "resume", gid)
                self.finish(decision, succeeded=["list_failed_services"])
                goal = self.store.get_goal(gid)
                self.assertNotIn("checkpoint", goal)
                self.assertNotEqual(goal["status"], "completed")
                controls.apply("sarah", "unfocus")
                if goal["status"] != "abandoned":
                    self.store.abandon_goal(gid)

    def test_paused_goal_holds_its_approval_unspent(self):
        gid = self.add("job")
        proposals = get_action_proposal_store("sarah")
        args = {"service": "x"}
        pid = proposals.propose("restart_service", args, goal_id=gid)
        proposals.approve(pid)
        controls.apply("sarah", "pause", gid)
        refused = proposals.validate_and_consume(pid, "restart_service", args)
        self.assertIn(f"goals resume {gid}", refused["error"])
        self.assertEqual(proposals.get(pid)["status"], "approved")
        controls.apply("sarah", "resume", gid)
        self.assertNotIn("error", proposals.validate_and_consume(pid, "restart_service", args))

    def test_operator_and_rounds_writing_at_once_stay_consistent(self):
        gid = self.add("job")
        code = ("import sys\nfrom modules.soul.goals import controls, rounds\n"
                "for n in range(25):\n"
                "    if sys.argv[1] == 'round':\n"
                "        rounds.finish_round('sarah', {'selected': {'goal_id': sys.argv[2]}},\n"
                "                            response='r', ran=[], succeeded=[])\n"
                "    else:\n"
                "        controls.apply('sarah', 'pause' if n % 2 == 0 else 'resume', sys.argv[2])\n")
        workers = [subprocess.Popen([sys.executable, "-B", "-c", code, kind, gid], cwd=ROOT)
                   for kind in ("round", "round", "operator")]
        self.assertEqual([w.wait(timeout=60) for w in workers], [0] * 3)
        goal = self.store.get_goal(gid)
        self.assertTrue(goal["paused"])
        self.assertEqual(sum(h["action"] == "set" for h in goal["history"]), 25)


class CheckpointTests(Case):
    def test_bounded_redacted_and_labelled(self):
        gid = self.add("job")
        secret = "password=hunter2secret "
        self.finish(self.choose(), response=secret + '"\n' * 900,
                    ran=[f"tool_{n:02}_{'x' * 30}" for n in range(30)])
        checkpoint = self.store.get_goal(gid)["checkpoint"]
        self.assertLessEqual(len(rounds.json.dumps(checkpoint, ensure_ascii=False)), 600)
        self.assertLessEqual(len(checkpoint["inference"]), 300)
        self.assertNotIn("hunter2", str(checkpoint))
        block = rounds.focus_lines("sarah", gid, True)
        self.assertIn("do not repeat what is already answered", block)
        self.assertIn("1 round(s)", block)

    def test_a_local_models_words_stay_from_a_cloud_model(self):
        gid = self.add("job")
        self.finish(self.choose(), response="private detail", local=True)
        self.assertIn("inference (not verified): private detail",
                      rounds.focus_lines("sarah", gid, True))
        self.assertNotIn("private detail", rounds.focus_lines("sarah", gid, False))
        self.finish(self.choose(), response="public detail", local=False)
        self.assertIn("public detail", rounds.focus_lines("sarah", gid, False))
