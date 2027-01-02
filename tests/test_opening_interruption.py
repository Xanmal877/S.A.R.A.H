# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#181: drive real initiative and CLI intake with gated providers and disposable state."""
import asyncio
from contextlib import asynccontextmanager, redirect_stdout
import io
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

import sarah_cli
from modules.mind import speak as her_voice
from modules import observation
from modules.audio.tts import tts
from modules.evals.sandbox import fake_tools, isolated
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.memory import conversation
from modules.reflection import initiative
from modules.soul import bearing
from modules.soul.goals import commitment
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID
from modules.soul.mental_state.mental_state import MentalState

WORDS = "I was hoping we could talk for a bit."
REQUEST = "I have something to ask first."
REPLY = "What is it?"
GUEST = "discord:guest"
WAIT = 5


class Gate:
    def __init__(self, answer):
        self.answer = answer
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def __call__(self, *args, **kwargs):
        self.entered.set()
        try:
            await asyncio.wait_for(self.release.wait(), WAIT * 3)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return self.answer


class OpeningInterruption(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(isolated(self.enterContext(TemporaryDirectory())))
        self.path = self.root / "state" / "sarah" / "conversations.json"
        mind = MentalState()
        mind.mbti.from_dict(bearing.load_soul("sarah")["mbti"])
        mind.needs.thirst = mind.needs.hunger = mind.needs.fatigue = 0
        mind.needs.loneliness = .9
        mind.drives.calculate_all(mind.needs, mind.mbti)
        self.agent = NS(character_id="sarah", inner_world=LiveWorld("sarah", load_home()),
                        soul=NS(mental_state=mind, identity=NS(summary=lambda: "Fixture Sarah")))

    @staticmethod
    async def drain(task):
        if not task.done():
            task.cancel()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), WAIT)

    @asynccontextmanager
    async def opening(self, *, bound=True):
        section = dict(enabled=True, initiate_speech=True)
        if bound:
            section["opening_reply"] = "owner_cli"
        (self.root / "hive_config.json").write_text(json.dumps({"inner_world": section}), encoding="utf-8")
        with commitment.edit_state("sarah") as state:
            state.pop("initiative", None)
        intent = initiative.choose(self.agent)
        self.assertEqual(intent, "seek_company")
        wording, playback = Gate(WORDS), Gate(True)
        client = NS(route="local", generate_response=wording)
        with patch.object(tts, "speak", new=AsyncMock(side_effect=playback.__call__)) as speak:
            task = asyncio.create_task(initiative.express(self.agent, intent, client, WAIT * 3))
            try:
                await asyncio.wait_for(wording.entered.wait(), WAIT)
                yield task, wording, playback, speak
            finally:
                await self.drain(task)

    def payload(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def assert_people(self, expected, character="sarah"):
        path = self.root / "state" / character / "conversations.json"
        people = json.loads(path.read_text(encoding="utf-8"))["people"] if path.exists() else {}
        self.assertEqual({person: [(turn["user"], turn["reply"]) for turn in turns]
                          for person, turns in people.items()}, expected)

    def assert_withdrawn(self, people):
        data = self.payload()
        self.assertNotIn("opening", data)
        self.assertNotIn("opening_attempt", data)
        self.assert_people(people)

    async def cli(self, client, *, interactive):
        with patch.object(sarah_cli.LLMClient, "from_node_config", return_value=client), \
                patch.object(sarah_cli, "SarahAgent", return_value=self.agent), \
                patch.object(sarah_cli, "LOCAL_OPERATOR_PERSON_ID", OWNER_PERSON_ID), \
                patch.object(sarah_cli, "register_all_tools"), \
                patch.object(sarah_cli, "_pasted", return_value=False), \
                patch.object(observation, "observe", return_value=()), fake_tools({}) as ran, \
                redirect_stdout(io.StringIO()):
            if interactive:
                with patch("builtins.input", side_effect=[REQUEST, "quit"]):
                    await sarah_cli.run_interactive()
            else:
                await sarah_cli.run_single_command(REQUEST)
            self.assertEqual(ran, [])

    async def test_owner_turn_during_wording_never_calls_tts(self):
        async with self.opening() as (task, wording, playback, speak):
            conversation.record_turn("sarah", OWNER_PERSON_ID, REQUEST, REPLY, local=True)
            playback.release.set()
            wording.release.set()
            result = await asyncio.wait_for(asyncio.shield(task), WAIT)
            speak.assert_not_called()
            self.assertIsNone(result)
            self.assert_withdrawn({OWNER_PERSON_ID: [(REQUEST, REPLY)]})

    async def test_cli_intake_without_completed_opening_withdraws_before_silent_reply(self):
        take = self.enterContext(patch.object(conversation, "take_owner_cli_opening",
                                              wraps=conversation.take_owner_cli_opening))
        for interactive, route in ((True, "local"), (False, "cloud")):
            with self.subTest(interactive=interactive):
                take.reset_mock()
                async with self.opening() as (task, wording, playback, speak):
                    self.assertIn("opening_attempt", self.payload())
                    self.assertNotIn("opening", self.payload())
                    decide = Gate("{}")
                    client = NS(route=route, is_local=route == "local", model="fixture", api_type="ollama",
                                generate_response=decide)
                    self.enterContext(patch.object(her_voice, "say", AsyncMock(return_value="")))  # she says nothing
                    request = asyncio.create_task(self.cli(client, interactive=interactive))
                    try:
                        await asyncio.wait_for(decide.entered.wait(), WAIT)
                        take.assert_called_once_with("sarah", OWNER_PERSON_ID, model_route=route)
                        self.assertFalse(request.done())
                        self.assert_people({})
                        playback.release.set()
                        wording.release.set()
                        result = await asyncio.wait_for(asyncio.shield(task), WAIT)
                        speak.assert_not_called()
                        self.assertIsNone(result)
                        decide.release.set()
                        await asyncio.wait_for(asyncio.shield(request), WAIT)
                        self.assert_withdrawn({})
                    finally:
                        await self.drain(request)

    async def test_cli_can_still_take_a_completed_opening_while_withdrawing_a_new_attempt(self):
        async with self.opening() as (task, wording, playback, _):
            wording.release.set()
            playback.release.set()
            self.assertIs(await asyncio.wait_for(asyncio.shield(task), WAIT), True)
        async with self.opening() as (task, wording, playback, speak):
            self.assertEqual(conversation.take_owner_cli_opening("sarah", OWNER_PERSON_ID, model_route="local"), WORDS)
            playback.release.set()
            wording.release.set()
            result = await asyncio.wait_for(asyncio.shield(task), WAIT)
            speak.assert_not_called()
            self.assertIsNone(result)
            self.assert_withdrawn({})

    async def assert_playback_stops(self, intervene):
        async with self.opening() as (task, wording, playback, speak):
            wording.release.set()
            await asyncio.wait_for(playback.entered.wait(), WAIT)
            self.assert_people({})
            intervene()
            done, _ = await asyncio.wait({task}, timeout=WAIT)
            self.assertIn(task, done, "unfinished playback was not withdrawn")
            self.assertIsNone(task.result())
            self.assertTrue(playback.cancelled.is_set())
            speak.assert_awaited_once_with(WORDS)

    async def test_pending_playback_stops_after_owner_turn(self):
        await self.assert_playback_stops(
            lambda: conversation.record_turn("sarah", OWNER_PERSON_ID, REQUEST, REPLY, local=True))
        self.assert_withdrawn({OWNER_PERSON_ID: [(REQUEST, REPLY)]})

    async def test_pending_playback_stops_after_clear(self):
        await self.assert_playback_stops(lambda: conversation.forget_conversation("sarah", OWNER_PERSON_ID))
        self.assert_withdrawn({})

    async def test_pending_playback_stops_without_discarding_replacement(self):
        await self.assert_playback_stops(lambda: conversation.begin_opening("sarah", "replacement-fixture"))
        self.assertEqual(self.payload()["opening_attempt"], "replacement-fixture")
        self.assertNotIn("opening", self.payload())
        self.assert_people({})

    async def test_pending_playback_stops_on_unreadable_store(self):
        await self.assert_playback_stops(lambda: self.path.write_text("{", encoding="utf-8"))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{")

    async def test_guest_and_unrelated_character_do_not_withdraw_owner_opening(self):
        async with self.opening() as (task, wording, playback, speak):
            for character, person in (("sarah", GUEST), ("nova", OWNER_PERSON_ID)):
                self.assertIsNone(conversation.take_owner_cli_opening(character, person, model_route="local"))
                conversation.record_turn(character, person, REQUEST, REPLY, local=True)
            wording.release.set()
            playback.release.set()
            self.assertIs(await asyncio.wait_for(asyncio.shield(task), WAIT), True)
            speak.assert_awaited_once_with(WORDS)
            self.assertEqual(self.payload()["opening"]["words"], WORDS)
            self.assert_people({GUEST: [(REQUEST, REPLY)]})
            self.assert_people({OWNER_PERSON_ID: [(REQUEST, REPLY)]}, character="nova")

    async def test_unbound_speech_is_unchanged_by_an_owner_turn(self):
        async with self.opening(bound=False) as (task, wording, playback, speak):
            conversation.record_turn("sarah", OWNER_PERSON_ID, REQUEST, REPLY, local=True)
            wording.release.set()
            playback.release.set()
            self.assertIs(await asyncio.wait_for(asyncio.shield(task), WAIT), True)
            speak.assert_awaited_once_with(WORDS)
            self.assert_withdrawn({OWNER_PERSON_ID: [(REQUEST, REPLY)]})
