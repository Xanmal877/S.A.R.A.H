"""#158: asked about a thing of her home that she knows nothing about, she is told that she does not know.

Live, a model answered three times of three that her window was closed; nothing had said so."""
from pathlib import Path
import tempfile
import unittest

from agents.sarah import SarahAgent
from modules.context import assemble_character_context, character_scope
from modules.evals import sandbox

LINE = "You do not know how these are now"


class Unknown(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(sandbox.isolated(Path(self.enterContext(tempfile.TemporaryDirectory())) / "root"))
        sandbox.seed(root, {"home": {"history": [], "facts": {"flowers": "open"}}}, "sarah", "local:operator")

    def context(self, request):
        with character_scope("sarah", "local:operator"):
            return assemble_character_context(SarahAgent(), local_model=False, request=request)

    def test_what_nothing_speaks_of_is_named(self):
        self.assertIn(f"{LINE}, so say that: window.", self.context("Is your window open?"))

    def test_nothing_is_added_otherwise(self):
        for request in (None, "Open a terminal window", "Are the flowers in your home open?", "How are you?"):
            with self.subTest(request=request):
                section = self.context(request)
                self.assertIn("the flowers were open", section)
                self.assertNotIn(LINE, section)


if __name__ == "__main__":
    unittest.main()
