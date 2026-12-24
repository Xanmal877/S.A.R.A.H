"""`sarah_cli.py "question"` prints the reply, not the personality line first."""
import contextlib
import io
import unittest
from unittest.mock import Mock

from modules.personalityModule import PersonalityModule


class QuietStartup(unittest.TestCase):
    def test_building_a_personality_prints_nothing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            module = PersonalityModule(agent=Mock(characterName="S.A.R.A.H"))
            module.DeterminePersonalityType()
        self.assertEqual(out.getvalue(), "")
        self.assertTrue(module.personalityType)


if __name__ == "__main__":
    unittest.main()
