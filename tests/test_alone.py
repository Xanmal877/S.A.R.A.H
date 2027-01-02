"""Alone she thinks without a model (#191): weeks of it, with a client that raises on any use."""
import ast
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_CODE = ("modules.llmClient", "modules.tools.tool_orchestrator")


def _lived(seed):
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "HOME": home, "SARAH_STATE_DIR": os.path.join(home, ".sarah")}
        done = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "alone_days.py"), str(seed)], cwd=ROOT,
                              env=env, capture_output=True, text=True, timeout=600)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(done.stdout)


def _file(name: str):
    path = ROOT.joinpath(*name.split("."))
    found = path.with_suffix(".py") if path.with_suffix(".py").is_file() else path / "__init__.py"
    return found if found.is_file() else None


def _imports(tree, load_time_only: bool):
    for node in ast.iter_child_nodes(tree):
        if load_time_only and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.module
            yield from (f"{node.module}.{alias.name}" for alias in node.names)
        yield from _imports(node, load_time_only)


def _loaded_by(start: list) -> set:
    seen, waiting = set(start), list(start)
    while waiting:
        name = waiting.pop()
        path = _file(name)
        parts = name.split(".")
        found = list(_imports(ast.parse(path.read_text(encoding="utf-8")), True)) if path else []
        for other in [*found, *(".".join(parts[:i]) for i in range(1, len(parts)))]:
            if other.startswith("modules") and _file(other) and other not in seen:
                seen.add(other)
                waiting.append(other)
    return seen


class NoModelInReach(unittest.TestCase):
    MINE = ("alone", "means", "musing", "notes")

    def test_loading_her_mind_and_her_hands_loads_no_model_code(self):
        loaded = _loaded_by([*(f"modules.mind.{name}" for name in self.MINE), "modules.tools.unattended",
                             "modules.reflection.reasons"])
        self.assertEqual(loaded & set(MODEL_CODE), set())

    def test_her_mind_names_no_model_code_even_inside_a_function(self):
        for name in self.MINE:
            tree = ast.parse((ROOT / "modules" / "mind" / f"{name}.py").read_text(encoding="utf-8"))
            self.assertEqual(set(_imports(tree, False)) & set(MODEL_CODE), set(), name)

    def test_the_notebook_has_enough_of_her_and_none_of_what_she_never_says(self):
        words = json.loads((ROOT / "modules" / "mind" / "notebook.json").read_text(encoding="utf-8"))
        sentences = [*words["spare"], *(s for group in ("say", "cross", "tired")
                                        for rows in words[group].values() for s in rows)]
        self.assertGreaterEqual(len(set(sentences)), 120)
        self.assertEqual([s for s in sentences if re.search(r"\bI feel\b|\blike an? |\bas a ", s)], [])


class TwoWeeks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ThreadPoolExecutor(2) as pool:
            cls.runs = dict(zip((7, 23), pool.map(_lived, (7, 23))))

    def test_no_model_is_used_and_no_round_fails(self):
        for seed, run in self.runs.items():
            self.assertEqual((run["model_calls"], run["errors"]), ([], 0), seed)
            self.assertGreater(sum(run["rounds"].values()), 40, seed)  # a quiet check is counted, not noted

    def test_his_goals_move_and_what_nothing_fits_is_said_once(self):
        for seed, run in self.runs.items():
            disk, services, sheet = (run["goals"][title] for title in (
                "Keep an eye on the disk space", "Check that no service is failing",
                "Sort my spreadsheet of expenses"))
            self.assertGreater(disk["rounds"], 5, seed)
            self.assertGreater(services["rounds"], 5, seed)
            self.assertEqual(sheet["rounds"], 1, seed)
            self.assertEqual(sum("spreadsheet" in t["line"] for t in run["thoughts"]), 1, seed)

    def test_the_cure_is_filed_once_for_each_failure_and_never_run(self):
        for seed, run in self.runs.items():
            rows = [row for row in run["proposals"] if row[0] == "restart_service"]
            self.assertEqual(rows, run["proposals"], seed)
            self.assertEqual({row[2] for row in rows} - {"proposed", "expired"}, set(), seed)
            days = sorted(row[3][:10] for row in rows)
            self.assertEqual(days, ["2027-03-02", "2027-03-07", "2027-03-12"], seed)  # one for each failure

    def test_no_line_of_hers_comes_twice_running_through_forty(self):
        for seed, run in self.runs.items():
            lines = [t["line"] for t in run["thoughts"]]
            for number, line in enumerate(lines):
                self.assertNotIn(line, lines[max(0, number - 40):number], seed)


if __name__ == "__main__":
    unittest.main()
