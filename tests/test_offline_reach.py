"""#193: offline he gets reports, his rows on the screen and her own line, with and without a voice."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import requests

from modules import ollama_key, recovery
from modules.files import shared
from modules.memory.conversation import recent_turns
from modules.mind import report, talk
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_her_mind import OWNER, Talking, Voice

SECRET = "the boiler pilot light fails in frost"


class Folders(Talking):
    """A shared folder he may write in, with an older and a newer note about the boiler."""

    def setUp(self):
        super().setUp()
        register_all_tools()
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "notes"
        self.folder.mkdir()
        self.note("old.md", f"# House\n{SECRET.capitalize()}. The roof is fine.\n", 1_700_000_000)
        self.note("new.md", "Shopping.\nThe boiler was serviced in May.\n", 1_750_000_000)
        shared.share(str(self.folder), False, write=True)

    def note(self, name, text, at):
        path = self.folder / name
        path.write_text(text)
        os.utime(path, (at, at))
        return path

    def talk(self, text, model=None):
        self.hands = ToolOrchestrator(model, agent=self.agent)
        return asyncio.run(talk.answer(self.agent, self.hands, model, text))


class Reports(Folders):
    def test_each_sentence_has_its_file_and_line_newest_first(self):
        reply = self.talk("What do my notes say about the boiler?")
        newer, older = f"{self.folder}/new.md:2: The boiler was serviced in May.", f"{self.folder}/old.md:2: "
        self.assertIn(newer, reply)
        self.assertIn(older + SECRET.capitalize() + ".", reply)
        self.assertLess(reply.index(newer), reply.index(older))
        self.assertNotIn("roof", reply)
        self.assertIn(f"Searched 2 files in: {self.folder}", reply)

    def test_filed_where_he_said_and_never_over_a_file(self):
        for name in ("report-boiler.md", "report-boiler-2.md"):
            reply = self.talk("Find everything about the boiler and write me a summary and save it in my notes folder")
            text = (self.folder / name).read_text()
            self.assertIn(str(self.folder / name), reply)
            self.assertIn(f"{self.folder}/new.md:2: The boiler was serviced in May.", text)
            self.assertNotIn("report-boiler", text)  # an earlier report is no source

    def test_nothing_found_says_what_was_searched(self):
        reply = self.talk("find everything about giraffes and write me a summary")
        self.assertIn('Report on "giraffes": nothing in your files says anything about it.', reply)
        self.assertIn(f"Searched 2 files in: {self.folder}", reply)

    def test_the_limit_is_said(self):
        self.note("many.md", "".join(f"Boiler visit {n}.\n" for n in range(9)), 1_760_000_000)
        with patch.dict(report.LIMITS, sentences=3):
            text = report.build("boiler")
        self.assertIn("(stopped at 3 of 11 sentences", text)
        self.assertEqual(text.count("many.md:"), 3)

    def test_without_a_writable_folder_nothing_is_written_and_he_is_told(self):
        shared.share(str(self.folder), False, write=False)
        reply = self.talk("find everything about the boiler and save it in a file")
        self.assertIn("not written", reply)
        self.assertIn(SECRET.capitalize(), reply)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["new.md", "old.md"])

    def test_a_voice_cannot_ask_for_a_file(self):
        heard = json.dumps({"said": [{"kind": "request", "deed": "search_files",
                                      "args": {"text": "boiler", "report": "boiler", "into": "notes"}}]})
        self.talk("boiler stuff, you know what to do", Voice(heard, "No idea."))
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["new.md", "old.md"])


class Cloud(Voice):
    is_local = False


class Rows(Folders):
    def test_a_cloud_voice_never_gets_the_rows_and_he_still_does(self):
        model = Cloud(line="Your notes. Read them yourself.")
        for text in ("What do my notes say about the boiler?", "search my files for boiler", "read old.md"):
            with self.subTest(text=text):
                reply = self.talk(text, model)
                self.assertTrue(reply.startswith("Your notes. Read them yourself.\n"), reply)
                self.assertIn(SECRET, reply.casefold())
        for prompt in model.prompts:
            self.assertNotIn("pilot light", prompt)
        self.assertNotIn("pilot light", str(recent_turns("sarah", OWNER)))
        self.assertNotIn("pilot light", str(self.hands.exchange))

    def test_a_local_voice_words_her_line_only(self):
        model = Voice(line="There. Look.")
        reply = self.talk("read old.md", model)
        self.assertEqual(reply.splitlines()[0], "There. Look.")
        self.assertIn("pilot light", reply)
        self.assertNotIn("pilot light", model.prompts[-1])

    def test_without_a_model_he_reads_the_rows_and_aloud_is_the_count(self):
        reply = self.talk("which files mention boiler?")
        rows = reply.split("\n")[1:]
        self.assertIn("old.md:2:", reply)
        self.assertEqual(self.hands.aloud, f"{reply.split(chr(10))[0]} {len(rows)} lines on your screen.")

    def test_where_the_reply_leaves_the_machine_nothing_is_read(self):
        hands = ToolOrchestrator(None, agent=self.agent, leaves_machine=True)
        reply = asyncio.run(talk.answer(self.agent, hands, None, "read old.md"))
        self.assertNotIn("pilot light", reply)


class Gone(Voice):
    """A cloud voice with the internet down."""
    is_local = False
    route = "cloud"

    async def generate_response(self, prompt, system_prompt=""):
        self.prompts.append(prompt)
        return "Error: Failed to connect to the LLM server."


class NoInternet(Folders):
    def test_a_look_up_is_named_and_not_tried_again(self):
        posts = []

        def unreachable(*args, **kwargs):
            posts.append(args)
            raise requests.exceptions.ConnectionError

        with patch.object(ollama_key, "read", return_value="k"), \
                patch.object(requests.Session, "post", unreachable):
            replies = [self.talk(f"look up the newest Blender version {n}") for n in ("", "please")]
        for reply in replies:
            self.assertIn("That needs the internet, and it is down.", reply)
            self.assertNotIn("Error", reply)
        self.assertEqual(len(posts), 1)

    def test_her_line_names_a_cloud_voice_that_is_gone_once(self):
        model = Gone()
        hands = ToolOrchestrator(recovery.watch(model), agent=self.agent)
        replies = [asyncio.run(talk.answer(self.agent, hands, model, text))
                   for text in ("read old.md", "search my files for boiler")]
        self.assertEqual(["my good voice" in reply for reply in replies], [True, False])
        self.assertEqual(len(model.prompts), 1)  # the second time it is left alone
        self.assertIn("pilot light", replies[1])

    def test_nothing_else_speaks_of_the_internet(self):
        for text in ("read old.md", "find the file called new", "good morning"):
            with self.subTest(text=text):
                self.assertNotIn("internet", self.talk(text).casefold())
