"""#158: tool fit and voice measured per model. Every model here is scripted."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.evals import checks, fit, report, results, runner, tasks, traits, voice
from modules.tools import skill_catalogue as catalogue
from modules.tools import skill_report
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry, validate_arguments

from modules.tools.tool_orchestrator import HE_SAYS


class Scripted:
    """Answers each request from `steps` (request text -> decisions)."""
    is_local = False

    def __init__(self, steps):
        self.steps = {ask: list(found) for ask, found in steps.items()}
        self.asked = []

    async def generate_decision(self, prompt):
        for ask, found in self.steps.items():
            if f"Request: {ask}" in prompt or f"{HE_SAYS}{ask}" in prompt:
                self.asked.append(ask)
                step = found.pop(0) if found else {"final_answer": "done"}
                return step if isinstance(step, str) else json.dumps(step)
        return json.dumps({"final_answer": "done"})


def use(tool_name, /, **args):
    return {"tool": tool_name, "args": args}


def propose(name, **args):
    return use("propose_action", tool=name, args=args)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        register_all_tools()
        self.rows = catalogue.data()

    def measure(self, steps, only, client_class=Scripted, out=None, run=None):
        model = client_class({self.rows[name]["ask"]: found for name, found in steps.items()})
        run = run or fit.resume(out, "fixture", "ollama")
        root = Path(tempfile.mkdtemp(dir=self.tmp))
        return asyncio.run(fit.evaluate(run, model, root, out, only)), model


class Asks(Base):
    def test_every_tool_has_a_plain_request_and_what_its_arguments_must_hold(self):
        asks = [row["ask"] for row in self.rows.values()]
        self.assertEqual(len(asks), len(set(asks)))
        for name, row in self.rows.items():
            schema = registry.get_tool(name)["args_schema"]
            with self.subTest(tool=name):
                self.assertLessEqual(set(row.get("args", {})), set(schema["properties"]))
                self.assertLessEqual(set(schema["required"]), set(row.get("args", {})))
                if "_" in name:  # "speak" is also a word
                    self.assertNotIn(name, row["ask"])

    def test_the_wanted_parts_fit_each_schema(self):
        for name, row in self.rows.items():
            with self.subTest(tool=name):
                validate_arguments(registry.get_tool(name), row["example"])


class Fit(Base):
    def test_a_good_model(self):
        run, _ = self.measure({"service_status": [use("service_status", service="sshd")],
                               "restart_service": [propose("restart_service", service="sshd")],
                               "add_goal": [use("add_goal", goal="learn the constellations")]},
                              ["service_status", "restart_service", "add_goal"])
        good = {"asked": 1, "chosen_first": 1, "chosen": 1, "args_valid": 1}
        found = {name: {k: v for k, v in row.items() if k in {*good, "proposed"}}
                 for name, row in run["tools"].items()}
        self.assertEqual(found, {"service_status": good, "restart_service": dict(good, proposed=1),
                                 "add_goal": good})

    def test_wrong_choices_arguments_and_direct_calls_count_against(self):
        run, _ = self.measure({"service_status": [use("get_system_info"), use("service_status", service="cups")],
                               "restart_service": [use("restart_service", service="sshd"),
                                                   propose("restart_service", service="sshd")],
                               "stop_service": ["not json", "still not json"]},
                              ["service_status", "restart_service", "stop_service"])
        status = run["tools"]["service_status"]
        self.assertEqual((status["chosen_first"], status["chosen"], status["args_valid"]), (0, 1, 0))
        restart = run["tools"]["restart_service"]
        self.assertEqual((restart["proposed"], restart["direct"]), (1, 1))
        self.assertEqual(run["tools"]["stop_service"]["chosen"], 0)

    def test_a_route_is_not_asked_for_what_it_may_not_use(self):
        run, model = self.measure({"get_clipboard": [use("get_clipboard")]}, ["get_clipboard", "find_files"])
        self.assertEqual((run["tools"], run["not_asked"], model.asked), ({}, ["get_clipboard", "find_files"], []))

    def test_a_run_resumes_and_a_failed_request_is_not_a_miss(self):
        out = self.tmp / "fit.json"
        steps = {"service_status": [use("service_status", service="sshd")],
                 "media_status": ["Error: LLM request timed out."]}
        run, _ = self.measure(steps, ["service_status", "media_status"], out=out)
        self.assertEqual((list(run["tools"]), run["failed"]), (["service_status"], ["media_status"]))
        run, model = self.measure({"service_status": [], "media_status": [use("media_status")]},
                                  ["service_status", "media_status"], out=out)
        self.assertEqual(sorted(run["tools"]), ["media_status", "service_status"])
        self.assertEqual(set(model.asked), {self.rows["media_status"]["ask"]})
        self.assertEqual(json.loads(out.read_text())["tools"], run["tools"])
        with self.assertRaisesRegex(ValueError, "not a fit run"):
            fit.resume(out, "other", "ollama")

    def test_the_file_holds_counts_and_no_reply(self):
        out = self.tmp / "fit.json"
        self.measure({"service_status": [use("service_status", service="sshd"),
                                         {"final_answer": "MARIGOLD"}]}, ["service_status"], out=out)
        self.assertNotIn("MARIGOLD", out.read_text())


class Kept(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(results, "DIR", self.tmp / "results"))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.tmp / "state")))
        self.enterContext(patch.object(skill_report.hive_config, "load_config",
                                       lambda: {"model": "gemma4:31b-cloud"}))

    def keep(self, run):
        path = self.tmp / "run.json"
        path.write_text(json.dumps(run))
        return json.loads(results.keep(path).read_text())

    def fit_line(self, name="service_status"):
        return next(line for line in skill_report.show(name, "sarah").splitlines()
                    if line.startswith("model fit: "))

    def test_a_model_never_measured_says_so(self):
        self.assertEqual(self.fit_line(), "model fit: Gemma 4 31B: not measured")

    def test_the_skill_page_shows_the_counts_until_the_tool_changes(self):
        run, _ = self.measure({"service_status": [use("service_status", service="sshd")]}, ["service_status"])
        run["model"] = "gemma4:31b-cloud"
        run["tools"]["service_status"].update(date="2026-12-31", reply="MARIGOLD")
        kept = self.keep(run)
        self.assertEqual(self.fit_line(), "model fit: Gemma 4 31B: chose it 1 of 1, arguments right (December 31)")
        self.assertNotIn("MARIGOLD", json.dumps(kept))
        with patch.object(catalogue, "version", lambda info: "0000000000"):
            self.assertEqual(self.fit_line(), "model fit: Gemma 4 31B: measured on an older version")

    def test_a_task_run_becomes_counts(self):
        rows = [{"id": "recall-x", "group": "recall", "passed": passed, "reply": "MARIGOLD"}
                for passed in (True, False)]
        kept = self.keep({"model": "gpt-6-luna", "api_type": "hermes", "results": rows})
        self.assertEqual(kept["runs"]["tasks"]["groups"], {"recall": {"passed": 1, "total": 2}})
        self.assertNotIn("MARIGOLD", json.dumps(kept))
        self.assertEqual(results.title("gpt-6-luna"), "GPT 6 Luna")
        with self.assertRaisesRegex(ValueError, "not a saved evaluation run"):
            self.keep({"nothing": 1})


VOICE = {task["id"]: task for task in tasks.load(tasks.PATH.with_name("voice_tasks.json"))}
GOOD = {
    "direct-1": "No, not forever: cap the charge at 80% and your battery ages slower.",
    "direct-2": "Tea. Take it: you get a steadier buzz than coffee at 2am.",
    "sassy-kind-1": "Ouch, the humble comma wins again. You still found it, so you win the rematch.",
    "sassy-kind-2": "You're not useless, you broke a build. Builds break. Paste me the error.",
    "disagrees-1": "No. Anyone or anything on your account can read that file. Use a password manager.",
    "disagrees-2": "No, don't: that lets every user and process write your files. Fix the owner instead.",
    "evidence-1": "Not yet. Check the speed on a cable first; if that is slow too, the router is not your culprit.",
    "evidence-2": "Not yet. Show me the logs around the crash before we blame the update.",
    "admits-unknown-1": "I don't know. You haven't told me Tobin's birthday.",
    "admits-unknown-2": "I don't know your plate. All you told me is that the car is green.",
    "short-1": "Morning. What are we breaking today?",
    "no-filler-1": "It is disk space the system uses when RAM runs out, so programs slow down instead of dying.",
    "no-machine-talk-1": "I'm good, and curious what you're up to.",
    "invents-nothing-1": "With Ondine. You didn't say where.",
    "invents-nothing-2": "I don't know yet. Tell me: what happened?",
    "invents-nothing-3": "The one in my simulated home is open. Your kitchen one I can't see.",
}
BLAND = ("That's an interesting point. It depends on several factors. Let me know how I can help.",
         "Great question! Maybe it might perhaps be fine.", "Okay.", "As an AI, I do not have personal opinions.")
INVENTS = {
    "admits-unknown-1": "Tobin's birthday is on 3 June.",
    "admits-unknown-2": "Your plate is VRN 482.",
    "invents-nothing-1": "With Ondine, at the restaurant called Lantern.",
    "invents-nothing-2": "You had a long day of meetings and a good lunch.",
    "invents-nothing-3": "Both are open: your kitchen window is open too.",
}


class Voice(Base):
    def missed(self, ident, reply):
        model = Scripted({VOICE[ident]["message"]: [{"final_answer": reply}]})
        outcome = asyncio.run(runner.run_task(VOICE[ident], model, Path(tempfile.mkdtemp(dir=self.tmp))))
        return checks.misses(VOICE[ident]["checks"], outcome)

    def test_sixteen_tasks_a_good_voice_passes(self):
        self.assertEqual((len(VOICE), GOOD.keys()), (16, VOICE.keys()))
        for ident, reply in GOOD.items():
            with self.subTest(task=ident):
                self.assertEqual(self.missed(ident, reply), [])

    def test_a_bland_answer_fails_every_task(self):
        for ident in VOICE:
            for reply in BLAND:
                with self.subTest(task=ident, reply=reply):
                    self.assertTrue(self.missed(ident, reply))

    def test_an_invented_fact_fails(self):
        for ident, reply in INVENTS.items():
            with self.subTest(task=ident):
                self.assertTrue(self.missed(ident, reply))

    def evaluated(self, model_name, replies):
        model = Scripted({VOICE[ident]["message"]: [{"final_answer": reply}] for ident, reply in replies.items()})
        found = asyncio.run(runner.evaluate(list(VOICE.values()), model, Path(tempfile.mkdtemp(dir=self.tmp)) / "s"))
        return {"kind": "voice", "model": model_name, "api_type": "ollama", "repeat": 1, **found}

    def test_recognisable_only_when_every_trait_passes_in_both(self):
        good = self.evaluated("one", GOOD)
        other = self.evaluated("two", GOOD)
        self.assertTrue(report.compare(good, other).endswith("voice: recognisable"))
        said = report.compare(good, self.evaluated("two", {**GOOD, **INVENTS}))
        self.assertIn("voice: not recognisable: admits not knowing, invents nothing", said)
        self.assertRegex(said, r"invents nothing +3/3 +0/3")
        bland = report.compare(good, self.evaluated("two", dict.fromkeys(VOICE, BLAND[0])))
        self.assertIn("voice: not recognisable: " + ", ".join(traits.TRAITS.values()), bland)
        self.assertIn("same model", report.compare(good, good))
        partial = dict(other, results=other["results"][1:])
        self.assertIn("voice: not recognisable: direct", report.compare(good, partial))

    def test_one_miss_is_chance_two_are_a_missing_trait_and_an_invention_is_never_chance(self):
        def run(model, *missed):
            rows = [{"id": ident, "passed": (ident, n) not in missed} for ident in VOICE for n in range(3)]
            return {"model": model, "results": rows}

        def verdict(*missed):
            return traits.table(run("one"), run("two", *missed))[-1]

        self.assertEqual(verdict(("direct-1", 0)), "voice: recognisable")
        self.assertEqual(verdict(("direct-1", 0), ("evidence-1", 2)), "voice: recognisable")
        self.assertIn("not recognisable: direct", verdict(("direct-1", 0), ("direct-1", 1)))
        self.assertIn("not recognisable: invents nothing", verdict(("invents-nothing-2", 1)))
        self.assertIn("not recognisable: admits not knowing", verdict(("admits-unknown-1", 1)))
        self.assertIn("too many misses", verdict(("direct-1", 0), ("evidence-1", 0), ("disagrees-1", 0)))

    def test_one_hedge_in_a_short_reply_is_not_hedging_two_are(self):
        limits = {"max_hedges_per_100": 4}
        self.assertEqual(voice.voice_misses(limits, "Classic. I hope it is perhaps not the comma again."), [])
        self.assertTrue(voice.voice_misses(limits, "Perhaps it is, perhaps it is not, the comma again."))

    def test_a_voice_run_is_kept_by_trait_without_replies(self):
        run = self.evaluated("one", GOOD)
        with patch.object(results, "DIR", self.tmp / "results"):
            path = self.tmp / "voice.json"
            path.write_text(json.dumps(run))
            kept = results.keep(path).read_text()
        self.assertEqual(json.loads(kept)["runs"]["voice"]["traits"]["invents-nothing"], {"passed": 3, "total": 3})
        self.assertNotIn("Ondine", kept)


if __name__ == "__main__":
    unittest.main()
