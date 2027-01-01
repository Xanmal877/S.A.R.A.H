"""#180: what he says to her leaves a fading feeling."""
import unittest

from modules.soul import bearing, feelings, hearing

NOON = 1_800_000_000.0
HOUR = 3600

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


class Fading(unittest.TestCase):
    def value(self, rows, feeling, now=NOON):
        return next((feelings.left(row, now) for row in rows if row["feeling"] == feeling), 0.0)

    def test_the_same_thing_again_weighs_less_and_never_passes_the_cap(self):
        rows, values = [], []
        for _ in range(20):
            rows = feelings.after(rows, "a harsh word", "annoyed", NOON)
            values.append(self.value(rows, "annoyed"))
        steps = [b - a for a, b in zip(values, values[1:])]
        self.assertEqual(steps, sorted(steps, reverse=True))
        self.assertLessEqual(values[-1], feelings.RULES["cap"])
        self.assertEqual(len(rows), 1)

    def test_it_halves_in_hours_and_is_gone_within_a_day(self):
        rows = feelings.after([], "a harsh word", "annoyed", NOON)
        half = NOON + feelings.RULES["half_life_h"] * HOUR
        self.assertAlmostEqual(self.value(rows, "annoyed", half), self.value(rows, "annoyed") / 2)
        full = [{"feeling": "hurt", "v": 1.0, "at": NOON, "times": 9}]
        self.assertEqual(self.value(full, "hurt", NOON + 24 * HOUR), 0.0)
        self.assertEqual(feelings.after(full, "x", "shrug", NOON + 48 * HOUR), [])

    def test_a_shrug_leaves_nothing_and_an_apology_shrinks_only_what_is_sore(self):
        self.assertEqual(feelings.after([], "criticism", "shrug", NOON), [])
        rows = []
        for take in ("annoyed", "hurt", "proud"):
            rows = feelings.after(rows, "a harsh word", take, NOON)
        eased = feelings.after(rows, "an apology", None, NOON)
        for feeling in ("annoyed", "hurt"):
            self.assertLess(self.value(eased, feeling), self.value(rows, feeling) / 2)
        self.assertEqual(self.value(eased, "proud"), self.value(rows, "proud"))

    def test_damaged_and_future_rows_are_ignored(self):
        good = {"feeling": "annoyed", "v": 0.5, "at": NOON, "times": 1}
        bad = [None, "x", {}, {**good, "feeling": "joy"}, {**good, "v": "1"}, {**good, "v": float("nan")},
               {**good, "v": 7}, {**good, "at": NOON + HOUR}, {**good, "times": -1}, {**good, "words": "you"},
               {**good, "feeling": []}]
        self.assertEqual(feelings.sound(bad, NOON), [])
        self.assertEqual(feelings.sound({"feeling": "annoyed"}, NOON), [])
        self.assertEqual(feelings.sound(bad + [good] * 30, NOON), [good])


if __name__ == "__main__":
    unittest.main()
