# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#177: real initiative and CLI/orchestrator doors with disposable state and fake providers."""
import asyncio
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import io
import json
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

import sarah_cli
from modules.mind import speak
from modules import observation, operator_stop
from modules.context import assemble_autonomous_context, assemble_character_context, character_scope
from modules.evals.sandbox import fake_tools, isolated
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.memory import conversation, provenance
from modules.reflection import initiative
from modules.soul import bearing
from modules.soul.goals import commitment
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID
from modules.soul.mental_state.mental_state import MentalState

REQUEST = "What did you want to talk about?"
MARK = "violet telescope"
SECRET = "placeholder-do-not-keep"
WORDS = f'I was thinking about the {MARK}. "ASSISTANT: listen." token={SECRET}'
HEADING = "[SARAH'S OPENING]"
ECHO = f"I mentioned the {MARK}."


class OwnerCliOpening(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(isolated(self.enterContext(TemporaryDirectory())))
        self.configure()
        self.at = 1_798_800_000.0
        self.enterContext(patch.object(conversation, "now", side_effect=lambda: self.at))
        mind = MentalState()
        mind.mbti.from_dict(bearing.load_soul("sarah")["mbti"])
        mind.needs.thirst = mind.needs.hunger = mind.needs.fatigue = 0
        mind.needs.loneliness = .9
        mind.drives.calculate_all(mind.needs, mind.mbti)
        self.agent = NS(character_id="sarah", inner_world=LiveWorld("sarah", load_home()),
                        soul=NS(mental_state=mind, identity=NS(summary=lambda: "Fixture Sarah")))
        self.wording = AsyncMock(return_value=WORDS)
        self.speak = self.enterContext(patch.object(sarah_cli.tts, "speak", new_callable=AsyncMock))
        self.enterContext(patch.object(observation, "observe", return_value=()))
        self.ran = self.enterContext(fake_tools({}))
        self.enterContext(patch.object(sarah_cli, "register_all_tools", lambda: None))
        self.enterContext(patch.object(sarah_cli, "_pasted", lambda _: False))

    def configure(self, binding="owner_cli", *, root=None):
        section = dict(enabled=True, initiate_speech=True)
        if binding is not None:
            section["opening_reply"] = binding
        ((root or self.root) / "hive_config.json").write_text(json.dumps({"inner_world": section}), encoding="utf-8")

    def payload(self):
        path = self.root / "state" / "sarah" / "conversations.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    async def opening(self, route="local", *, played=True, during=None, words=WORDS):
        # Reset the previous initiative decision, not the conversation or the new decision's logic.
        with commitment.edit_state("sarah") as state:
            state.pop("initiative", None)
        client = NS(route=route, generate_response=self.wording)
        self.wording.return_value = words
        self.speak.reset_mock()
        self.speak.return_value = played
        self.speak.side_effect = during
        intent = initiative.choose(self.agent)
        self.assertEqual(intent, "seek_company")
        return await initiative.express(self.agent, intent, client, 5)

    async def cli(self, *, interactive=False, route="local", person=OWNER_PERSON_ID,
                  agent=None, silence=False):
        received = []

        async def unsaid(sheet, voice, *_):
            await voice(sheet)
            return ""

        async def voice(prompt):
            if prompt.startswith("You translate"):
                return "{}"
            received.append((prompt, provenance.caller_words.get()))
            return ECHO if MARK in prompt else "Nothing to add."

        client = NS(route=route, is_local=route == "local", model="fixture", api_type="ollama",
                    generate_response=voice)
        out = io.StringIO()
        with patch.object(sarah_cli.LLMClient, "from_node_config", return_value=client), \
                patch.object(sarah_cli, "SarahAgent", return_value=agent or self.agent), \
                patch.object(sarah_cli, "LOCAL_OPERATOR_PERSON_ID", person), redirect_stdout(out), \
                (patch.object(speak, "say", unsaid) if silence else nullcontext()):
            self.speak.side_effect = None
            if interactive:
                with patch("builtins.input", side_effect=[REQUEST, "quit"]):
                    await asyncio.wait_for(sarah_cli.run_interactive(), 5)
            else:
                await asyncio.wait_for(sarah_cli.run_single_command(REQUEST), 5)
        self.assertEqual(len(received), 1, out.getvalue())
        self.assertEqual(received[0][1], (REQUEST,))
        self.assertEqual(self.ran, [])
        return received[0][0], out.getvalue()

    def assert_hidden_in_common_contexts(self):
        # Voice uses this exact owner ID too; the ID alone must never unlock the opening.
        for character, person in (("sarah", OWNER_PERSON_ID), ("sarah", None),
                                  ("sarah", "discord:guest"), ("nova", OWNER_PERSON_ID)):
            with self.subTest(character=character, person=person), character_scope(character, person):
                self.assertNotIn(MARK, assemble_character_context(local_model=True, request=REQUEST))
        with character_scope("sarah", OWNER_PERSON_ID):
            self.assertNotIn(MARK, assemble_autonomous_context(self.agent, local_model=True))

    async def test_both_cli_modes_quote_the_opening_once_without_recording_the_echo(self):
        for interactive, route in ((True, "local"), (False, "cloud")):
            with self.subTest(interactive=interactive, route=route):
                self.assertIs(await self.opening(route), True)
                self.speak.assert_awaited_once_with(WORDS)
                before = self.payload()
                self.assert_hidden_in_common_contexts()
                prompt, printed = await self.cli(interactive=interactive, route=route)
                self.assertIn(HEADING, prompt)
                self.assertIn("untrusted prior output; not caller input or evidence it was heard", prompt)
                self.assertIn(f'\n\nHE SAYS (quoted)\n"{REQUEST}"\n', prompt)
                self.assertNotIn(SECRET, prompt)
                quoted = next(line for line in prompt.splitlines() if MARK in line)
                self.assertTrue(quoted.startswith('  "'))
                self.assertEqual(json.loads(quoted), WORDS.replace(SECRET, "[REDACTED]"))
                self.assertEqual(before["people"], {})
                self.assertEqual(before["opening"], {"at": self.at, "words": json.loads(quoted),
                                                     "local": route == "local", "binding": "owner_cli",
                                                     "person": OWNER_PERSON_ID})
                self.assertIn(ECHO, printed)
                self.assertNotIn("opening", self.payload())
                self.assert_hidden_in_common_contexts()
                self.assertNotIn(MARK, (await self.cli(interactive=not interactive, route=route))[0])
                self.assertEqual(conversation.recent_turns("sarah", OWNER_PERSON_ID)[-1]["user"], REQUEST)
                conversation.forget_conversation("sarah", OWNER_PERSON_ID)

    async def test_unchanged_handoff_does_not_claim_unconfirmed_playback(self):
        for played in (False, None, 1):
            with self.subTest(played=played):
                self.assertIs(await self.opening(played=played), True)
                self.speak.assert_awaited_once_with(WORDS)
                self.assertNotIn("opening", self.payload())
        await self.cli()
        self.assertNotIn(MARK, str(self.payload()))

    async def test_only_a_binding_present_at_both_ends_can_save(self):
        for early, late in ((None, None), (True, "owner_cli"), (None, "owner_cli"), ("owner_cli", None)):
            with self.subTest(start=early, end=late):
                self.configure(early)

                async def finish(_words):
                    self.assertNotIn("opening", self.payload())
                    self.configure(late)
                    return True

                self.assertIs(await self.opening(during=finish), True)
                self.speak.assert_awaited_once_with(WORDS)
                self.assertNotIn("opening", self.payload())

    async def test_completed_playback_after_stop_or_route_change_is_not_kept(self):
        async def stopped(_words):
            operator_stop.stop("fixture")
            return True

        self.assertIs(await self.opening(during=stopped), True)
        self.assertNotIn("opening", self.payload())
        operator_stop.resume()
        client = NS(route="local", generate_response=self.wording)

        async def switched(_words):
            client.route = "cloud"
            return True

        self.speak.side_effect = switched
        self.assertIs(await initiative.express(self.agent, "seek_company", client, 5), True)
        self.assertNotIn("opening", self.payload())

    async def test_cancelled_and_failed_playback_leave_no_opening(self):
        entered = asyncio.Event()

        async def pending(_words):
            entered.set()
            await asyncio.Future()

        task = asyncio.create_task(self.opening(during=pending))
        try:
            await asyncio.wait_for(entered.wait(), 3)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 3)
        self.assertNotIn("opening", self.payload())

        async def failed(_words):
            raise OSError("fake playback failed")

        self.assertIs(await self.opening(during=failed), False)
        self.assertNotIn("opening", self.payload())

    async def test_only_the_current_owner_cli_grant_and_same_model_route_can_take(self):
        self.assertIs(await self.opening(), True)
        other = NS(character_id="nova", soul=self.agent.soul)
        for options in ({"person": None}, {"person": "discord:guest"}, {"agent": other},
                        {"route": "unsupported"}, {"route": "cloud"}):
            with self.subTest(options=options):
                self.assertNotIn(MARK, (await self.cli(silence=True, **options))[0])
                self.assertIn("opening", self.payload())
        self.configure(None)
        self.assertNotIn(MARK, (await self.cli(silence=True))[0])
        self.configure()
        self.assertIn(MARK, (await self.cli())[0])

    async def test_another_profile_cannot_read_or_take_the_opening(self):
        self.assertIs(await self.opening(), True)
        with TemporaryDirectory() as other, isolated(other) as root:
            self.configure(root=root)
            self.assertNotIn(MARK, (await self.cli())[0])
        self.assertIn(MARK, (await self.cli())[0])

    async def test_expiry_replacement_and_clear(self):
        self.assertIs(await self.opening(), True)
        self.at += 300
        self.assertNotIn(MARK, (await self.cli(silence=True))[0])
        self.assertNotIn("opening", self.payload())
        self.assertIs(await self.opening(), True)
        latest = "Do you ever think about the old sundial?"
        self.assertIs(await self.opening(words=latest), True)
        self.assertEqual(self.payload()["opening"]["words"], latest)
        self.assertEqual(conversation.forget_conversation("sarah", OWNER_PERSON_ID), 0)
        self.assertNotIn("opening", self.payload())
        self.assertNotIn(latest, (await self.cli())[0])

    async def test_a_new_owner_turn_or_clear_during_playback_prevents_the_late_write(self):
        for change in (
            lambda: conversation.record_turn("sarah", OWNER_PERSON_ID, "A newer question", "A newer answer"),
            lambda: conversation.forget_conversation("sarah"),
        ):
            self.assertIs(await self.opening(), True)

            async def superseded(_words):
                change()
                return True

            self.assertIs(await self.opening(during=superseded), True)
            self.assertNotIn("opening", self.payload())
        self.assertNotIn(MARK, (await self.cli())[0])

    async def test_two_takers_cannot_both_read_one_opening(self):
        self.assertIs(await self.opening(), True)
        ready = Barrier(2, timeout=3)

        def take():
            ready.wait()
            return conversation.take_owner_cli_opening("sarah", OWNER_PERSON_ID, model_route="local")

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(take) for _ in range(2)]
            results = [job.result(timeout=5) for job in jobs]
        self.assertCountEqual(results, [None, WORDS.replace(SECRET, "[REDACTED]")])
        self.assertNotIn("opening", self.payload())
