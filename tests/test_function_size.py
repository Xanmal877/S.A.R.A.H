"""Owner rule: no function over 100 lines. Fails with the offenders, so a new
long function is caught when it is written, not in a later audit."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 100
SKIP = {".git", ".venv", "venv", "tests", "__pycache__"}


def _long_functions():
    found = []
    for path in sorted(ROOT.rglob("*.py")):
        if SKIP & set(path.relative_to(ROOT).parts):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = node.end_lineno - node.lineno + 1
                if length > LIMIT:
                    found.append(f"{path.relative_to(ROOT)}:{node.lineno} {node.name} {length}")
    return found


class FunctionSize(unittest.TestCase):
    def test_no_function_is_over_the_limit(self):
        self.assertEqual(_long_functions(), [])

    def test_the_scan_reads_the_code(self):
        count = sum(isinstance(n, ast.FunctionDef) for p in (ROOT / "modules").rglob("*.py")
                    for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))))
        self.assertGreater(count, 300)


if __name__ == "__main__":
    unittest.main()
