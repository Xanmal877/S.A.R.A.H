import ast
import collections
import csv
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "docs" / "SARAH_Implementation_Matrix.csv"
STATUSES = {"Existing", "Incomplete", "Missing", "Reuse / duplicate", "Unknown"}
EVIDENCE = ("verification_evidence", "finding_and_disposition", "evidence_anchors")
NAMED = re.compile(r"(?<![\w/~.{-])((?:tests|modules|scripts|docs|agents)/[\w./-]+?"
                   r"\.(?:py|json|md|csv|sh))(?:::(\w+))?")


# A brace list abbreviates several paths, some in another repository.
BRACES = re.compile(r"\{[^{}]*\}")


def read_rows():
    with MATRIX.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle, strict=True))


def functions(path):
    return {node.name for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


class ImplementationMatrixTest(unittest.TestCase):
    def test_the_file_parses_with_every_cell(self):
        rows = read_rows()
        self.assertTrue(rows)
        for row in rows:
            self.assertNotIn(None, row, row["id"])
            self.assertTrue(all(value for value in row.values()), row["id"])

    def test_ids_are_unique(self):
        counts = collections.Counter(row["id"] for row in read_rows())
        self.assertEqual([], [key for key, count in counts.items() if count > 1])

    def test_every_status_is_a_known_word(self):
        wrong = {row["id"]: row["implementation_status"] for row in read_rows()
                 if row["implementation_status"] not in STATUSES}
        self.assertEqual({}, wrong)

    def test_every_named_test_and_file_exists(self):
        missing = []
        for row in read_rows():
            for column in EVIDENCE:
                for path, name in NAMED.findall(BRACES.sub("{}", row[column])):
                    target = ROOT / path
                    if not target.is_file() or (name and name not in functions(target)):
                        missing.append(f"{row['id']}: {path} {name}".strip())
        self.assertEqual([], missing)

    def test_an_existing_row_names_something_that_was_looked_at(self):
        bare = [row["id"] for row in read_rows()
                if row["implementation_status"] == "Existing"
                and not (NAMED.search(row["verification_evidence"])
                         or "live " in row["verification_evidence"])]
        self.assertEqual([], bare)


if __name__ == "__main__":
    unittest.main()
