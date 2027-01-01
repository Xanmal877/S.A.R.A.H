"""#180: what he says to her leaves a fading feeling."""
import unittest

from modules.soul import bearing, hearing

HEARD = (
    ("you're the worst", "a harsh word"), ("You are so useless.", "a harsh word"), ("you idiot", "a harsh word"),
    ("shut up", "a harsh word"), ("I hate you, Sarah.", "a harsh word"), ("ugh, you're stupid", "a harsh word"),
    ("You’re a piece of junk!", "a harsh word"), ("you got that wrong", "criticism"),
    ("Your answer was really bad.", "criticism"), ("you never listen to me", "criticism"),
    ("you messed that up again", "criticism"), ("good job", "praise"), ("Well done, Sarah!", "praise"),
    ("you're the best", "praise"), ("thanks, you're brilliant", "praise"), ("you nailed it", "praise"),
    ("I love you", "affection"), ("i missed you so much", "affection"), ("you're so sweet", "affection"),
    ("you're cute", "flirting"), ("marry me", "flirting"), ("are you ok?", "worry about you"),
    ("I'm worried about you.", "worry about you"), ("you little gremlin", "teasing or a playful insult"),
    ("you're such a nerd", "teasing or a playful insult"), ("sorry", "an apology"),
    ("I'm sorry I called you useless.", "an apology"), ("i didn't mean that", "an apology"),
    ("You're useless. I'm sorry.", "a harsh word"), ("Open the file. You're the best!", "praise"),
)
NOT_HEARD = (
    "my boss is the worst", "the book is trash", "thank you for the file", "this printer is useless",
    "you're not useless", "are you stupid?", "if you're useless I will replace you", 'he called me "useless"',
    '"you\'re the worst"', "`you idiot`", "> you're the worst", "you're the worst\nsays the log",
    "My boss said you're useless.", "translate: you're the worst", "print('you are useless')",
    "you = useless", "I love this song", "good job on his part, terrible on mine",
    "sorry, what was the file name?", "she told me. you're the worst.", "the worst", "how are you?",
    "write a poem that says I love you", "is the test wrong?", "that film was the best",
    "you're the only one who knows the wifi name", "I love you like a hole in the head, said the villain",
    "we should shut up shop", "I like your idea", "",
)


class Hearing(unittest.TestCase):
    def test_remarks_about_her_are_heard(self):
        self.assertGreaterEqual(len(HEARD), 25)
        for text, kind in HEARD:
            with self.subTest(text=text):
                self.assertEqual(hearing.remark(text), kind)

    def test_everything_else_is_not(self):
        self.assertGreaterEqual(len(NOT_HEARD), 25)
        for text in NOT_HEARD:
            with self.subTest(text=text):
                self.assertIsNone(hearing.remark(text))

    def test_every_kind_is_one_bearing_knows(self):
        self.assertLessEqual(set(hearing.RULES["kinds"]) - {"an apology"}, set(bearing.RULES["fits"]))


if __name__ == "__main__":
    unittest.main()
