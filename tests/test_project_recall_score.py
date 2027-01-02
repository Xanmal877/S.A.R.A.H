"""Four projects that share their words (#195): a question gets its own project's answer."""
import unittest

from modules.memory import recall
from tests.test_project_scope import Home

PROJECTS = ("falcon", "otter", "purple horizons", "tides")

# (topic, value with the project's own word, question). Every project holds every topic.
FACTS = (
    ("server port", "80{n}1", "which port does the {p} server listen on?"),
    ("build time", "the build takes {n}3 minutes", "how long does the {p} build take?"),
    ("deploy day", "deploys go out on day {n}", "when is the {p} deploy day?"),
    ("test command", "run make check{n}", "what is the {p} test command?"),
    ("database", "postgres cluster {n}", "which database does {p} use?"),
    ("release branch", "release/{n}.0", "what is the release branch of {p}?"),
    ("log folder", "/var/log/app{n}", "where is the {p} log folder?"),
)
# (what happened, question about it)
EPISODES = (
    ("the server crashed after the update, restart {n} fixed it", "what happened to the {p} server after the update?"),
    ("the build failed on a missing header number {n}", "why did the {p} build fail?"),
    ("we agreed to drop the old login page, ticket {n}", "what did we agree about the {p} login page?"),
)
GENERAL = ("the server room key is in the drawer", "the build machine is loud", "test results go to email",
           "release notes are written by hand", "the database backup runs nightly",
           "deploy checklists live on paper", "log rotation keeps a week", "ports above 8000 are free")


# Records no question asks for: the same words again, in every project.
NOISE = ("cleaned the server logs {n}", "renamed a build script {n}", "the release branch was tagged {n}")


class Measured(Home):
    def setUp(self):
        super().setUp()
        self.cases = []
        for n, project in enumerate(PROJECTS, 1):
            for topic, value, question in FACTS:
                value = value.format(n=n)
                self.facts.assert_fact(topic, value, project=project)
                self.cases.append((project, value, question.format(p=project)))
            for happened, question in EPISODES:
                happened = happened.format(n=n)
                self.episodes.record("task", happened, project=project, salience=n / 10)
                self.cases.append((project, happened, question.format(p=project)))
            for noise in NOISE:
                self.episodes.record("task", noise.format(n=n), project=project, salience=0.8)
        for words in GENERAL:
            self.episodes.record("note", words, salience=0.9)

    def first_three(self, question):
        terms = recall.terms(question)
        facts = self.facts.retrieve(terms=terms, limit=3)
        episodes = self.episodes.retrieve(terms=terms, limit=3)
        # The store that holds the answer is the reader a talk asks: each is held to its own first three.
        return ([(row.get("project"), row["value"]) for row in facts],
                [(row["project"], row["content"]) for row in episodes])

    def test_the_right_project_and_never_another(self):
        self.assertGreaterEqual(len(self.cases), 40)
        self.assertGreaterEqual(self.facts.count() + self.episodes.count(), 60)
        wrong, missed = [], []
        for project, answer, question in self.cases:
            found = self.first_three(question)
            wrong += [(question, row) for rows in found for row in rows if row[0] not in (None, project)]
            if not any((project, answer) in rows for rows in found):
                missed.append(question)
        print(f"\nproject recall: {len(self.cases) - len(missed)} of {len(self.cases)} right in the first three, "
              f"{len(wrong)} wrong-project rows")
        self.assertEqual(wrong, [])
        self.assertGreaterEqual(len(self.cases) - len(missed), len(self.cases) * 9 // 10, missed)


if __name__ == "__main__":
    unittest.main()
