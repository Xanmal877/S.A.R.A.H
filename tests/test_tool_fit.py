"""#158: tool fit and voice measured per model. Every model here is scripted."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.evals import fit, results
from modules.tools import skill_catalogue as catalogue
from modules.tools import skill_report
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry, validate_arguments


class Scripted:
    """Answers each request from `steps` (request text -> decisions)."""
    is_local = False

    def __init__(self, steps):
        self.steps = {ask: list(found) for ask, found in steps.items()}
        self.asked = []

    async def generate_decision(self, prompt):
        for ask, found in self.steps.items():
            if f"Request: {ask}" in prompt:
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
        self.assertEqual(run["tools"]["restart_service"]["proposed"], 0)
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


if __name__ == "__main__":
    unittest.main()
