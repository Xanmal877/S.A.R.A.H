"""#171: who she is, how she feels and how she takes a remark come from her soul, as in Sakilera's Guide."""
import unittest

from agents.sarah import SarahAgent
from modules.soul import bearing
from modules.soul.mental_state.mental_state import MentalState
from test_lean_prompt import Case


class Bearing(Case):
    def mind(self):
        return SarahAgent().soul.mental_state

    def takes(self, mind):
        terms = bearing._terms(mind)
        return {remark: bearing.take(terms, remark) for remark in bearing.RULES["fits"]}

    def test_her_soul_takes_teasing_as_fun_and_is_never_hurt(self):
        takes = self.takes(self.mind())
        self.assertEqual(takes["teasing or a playful insult"], "amused")
        self.assertEqual(takes["praise"], "proud")
        self.assertEqual(takes["his small news and mishaps"], "amused")
        self.assertEqual(takes["his real pain: a death, feeling worthless, giving up"], "worried")
        self.assertNotIn("hurt", takes.values())
        self.assertNotIn("touched", takes.values())

    def test_her_mood_changes_how_she_takes_the_same_words(self):
        mind = self.mind()
        self.assertEqual(self.takes(mind)["criticism"], "shrug")
        mind.drives.stress, mind.drives.effort = 0.8, 0.9
        self.assertEqual(self.takes(mind)["criticism"], "annoyed")
        self.assertIn("criticism", bearing.toward_him(mind).split("it annoys you")[0].splitlines()[-1])
        self.assertIn("on edge", mind.get_summary())
        self.assertIn("worn out", mind.get_summary())

    def test_another_soul_is_another_person(self):
        mind = self.mind()
        mine = bearing.person(mind)
        mind.mbti.nature, mind.mbti.identity, mind.mbti.energy = 90, 15, 20
        mind.enneagram.values = {**mind.enneagram.values, "helper": 0.9, "challenger": 0.1}
        self.assertNotEqual(bearing.person(mind), mine)
        self.assertEqual(self.takes(mind)["affection"], "touched")

    def test_every_drive_and_take_in_the_rules_exists(self):
        mind = self.mind()
        for name in bearing.RULES["mood_words"]:
            self.assertTrue(hasattr(mind.drives, name), name)
        for fits in bearing.RULES["fits"].values():
            self.assertLessEqual(set(fits), set(bearing.RULES["take_words"]) & set(bearing.RULES["pull"]))

    def test_without_a_personality_nothing_is_said(self):
        self.assertEqual(bearing.toward_him(MentalState()), "")


if __name__ == "__main__":
    unittest.main()
