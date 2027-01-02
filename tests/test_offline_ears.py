"""#193: his files, projects and workers are heard by rule, with no translator."""
import unittest

from modules.mind import ears

TOOLS = ("find_files", "search_files", "read_shared_file", "list_projects", "project_status", "worker_status",
         "worker_report", "stop_worker", "start_worker", "move_shared_file", "bin_shared_file",
         "undo_file_change", "service_status", "stop_service", "start_service")
KNOWN = ears.Lists({tool: tool for tool in TOOLS}, own={
    "folder": ["notes", "work"], "project": ["lantern", "boat"],
    "worker": {"tests": "job-aaaaaa", "backup": "", "": "job-aaaaaa"},
    "live": ["job-aaaaaa", "job-0123ab"],
    "change": {"": 7, "moved": 5}})

HEARD = {
    ("find_files", "name"): (
        "find the file called plan", "find my boiler.md", "where is my budget.csv?", "where is the file plan",
        "list my md files", "show me all the files ending in .txt", "do I have a file called recipes?"),
    ("find_files", "folder"): (
        "what's new in notes?", "what is new in my work folder", "what changed in notes lately?",
        "show me the newest files in work", "anything new in notes?", "what's new in my files?"),
    ("search_files", "text"): (
        "search my files for boiler", "grep my notes for the boiler", "look for kettle in my notes",
        "which files mention boiler?", "does any of my notes mention Ada?", "where did I write about the boiler?"),
    ("read_shared_file", "path"): (
        "read plan.md", "read me the file notes/plan.md out loud", "read out budget.csv",
        "show me plan.md", "what's in plan.md?", "what does plan.md say?"),
    ("search_files", "report"): (
        "what do my notes say about the boiler?", "find everything about the boiler and write me a summary",
        "write me a report on the boiler from my notes", "summarise what my files say about the boiler",
        "tell me what my notes say about the boiler",
        "find everything about the boiler and write me a summary and save it in my notes folder"),
    ("list_projects", None): (
        "which projects have uncommitted work?", "which of my projects have open work?", "how are my projects?",
        "list my projects", "what's still open in my projects?", "which projects need attention?"),
    ("project_status", "name"): (
        "how is lantern doing?", "how's the boat project?", "status of lantern", "check on the lantern project",
        "where are we with boat?", "what's open in lantern?"),
    ("worker_status", None): (
        "is any job running?", "what are my workers doing?", "job status", "what jobs are running?",
        "is the tests job done?", "how is the tests worker doing?", "read the backup report"),
    ("worker_report", "job"): (
        "read the report of the tests job", "show me the tests report", "what did the tests worker report?",
        "how did the tests job go?", "give me the report from tests", "read the report of job-0123ab"),
    ("stop_worker", "job"): (
        "stop the tests job", "kill the tests worker", "cancel the job", "stop the worker", "call off tests",
        "end the tests job"),
    ("start_worker", "worker"): (),
    ("move_shared_file", "to"): (
        "move plan.md to done", "move the file notes/plan.md into the work folder", "rename plan.md to boiler.md",
        "put plan.md into the work folder", "please move plan.md to work", "could you rename a.txt to b.txt?"),
    ("bin_shared_file", "path"): (
        "bin old.txt", "delete the file old.txt", "put old.txt in the bin", "throw old.txt away",
        "move old.txt to the trash", "remove notes/old.txt"),
    ("undo_file_change", "number"): (
        "undo file change 3", "take back file change 3", "undo the last move", "take that change back",
        "put the file back where it was", "undo that rename"),
}

NOT_AN_ORDER = (
    "I could not find the file plan.md yesterday.", "the file plan.md is wrong", "finding files is tedious",
    "what's new with you?", "notes are a good idea", "I changed a lot in notes lately",
    "I searched my files for hours", "you should search my files for boiler some day",
    "my files mention nothing I like", "I read plan.md last night", "reading plan.md made me sleepy",
    "plan.md says a lot", "my notes say nothing about boilers", "she wrote a summary of the boiler",
    "which projects do you like?", "lantern is doing my head in", "I stopped working on the lantern project",
    "the tests job was a nightmare", "I had to kill the tests worker myself", "never stop the tests job",
    "reports bore me", "I moved plan.md to done already", "do not delete old.txt", "I binned old.txt",
    "should I delete old.txt?", "deleting old.txt would be silly", "you could undo the last move if you liked",
    "undo is my favourite button", "he said: \"bin old.txt\"")


def heard(text, known=KNOWN):
    return ears.by_rule(text, known)[0]


class ByRule(unittest.TestCase):
    def test_each_wording_names_its_deed(self):
        for (tool, arg), wordings in HEARD.items():
            for text in wordings:
                if text in ("read the backup report",):
                    continue
                with self.subTest(text=text):
                    found = heard(text)
                    self.assertEqual([entry.deed for entry in found], [tool], found)
                    if arg:
                        self.assertIn(arg, found[0].args)

    def test_what_is_said_about_them_orders_nothing(self):
        own = {tool for tool, _ in HEARD}
        for text in NOT_AN_ORDER:
            with self.subTest(text=text):
                found = heard(text)
                if text.startswith("he said"):  # pasted words are dropped by hear, not by the rules
                    continue
                self.assertEqual([entry.deed for entry in found if entry.deed in own], [])

    def test_the_arguments_are_the_ones_he_meant(self):
        for text, args in (
                ("read the report of the tests job", {"job": "job-aaaaaa"}),
                ("cancel the job", {"job": "job-aaaaaa"}),
                ("undo the last move", {"number": 5}),
                ("undo the last change", {"number": 7}),
                ("list my md files", {"name": "*.md"}),
                ("what's new in my files?", {"name": "*", "folder": "*"}),
                ("what do my notes say about the boiler?", {"text": "the boiler", "report": "yes"}),
                ("find everything about Ada and save it in a file", {"text": "Ada", "report": "yes", "into": ""}),
                ("find everything about Ada and put it in my work folder",
                 {"text": "Ada", "report": "yes", "into": "work"})):
            with self.subTest(text=text):
                self.assertEqual(heard(text)[0].args, args)

    def test_a_job_that_ended_is_not_said_to_be_stopped(self):
        ended = ears.Lists(KNOWN.deeds, own={**KNOWN.own, "live": []})
        self.assertEqual(heard("stop the tests job", ended)[0].deed, "worker_status")

    def test_a_worker_that_never_ran_has_only_a_status(self):
        self.assertEqual(heard("read the backup report")[0].deed, "worker_status")

    def test_names_he_does_not_have_are_not_heard(self):
        empty = ears.Lists(KNOWN.deeds)
        for text in ("how is lantern doing?", "what's new in notes?", "show me the tests report"):
            with self.subTest(text=text):
                self.assertNotIn(heard(text, empty)[0].deed if heard(text, empty) else "",
                                 ("project_status", "find_files", "worker_report"))

    def test_quoted_words_order_nothing(self):
        import asyncio
        found = asyncio.run(ears.hear('he said: "bin old.txt"', KNOWN))
        self.assertEqual([entry.deed for entry in found], [""])


if __name__ == "__main__":
    unittest.main()
