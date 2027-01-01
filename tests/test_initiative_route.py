# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#177: drive real initiative with disposable state and event-gated providers."""
import asyncio
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from modules.audio.tts import tts
from modules.evals.sandbox import isolated
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.reflection import initiative
from modules.soul import bearing
from modules.soul.goals import commitment
from modules.soul.mental_state.mental_state import MentalState

WORDS = "I was hoping we could talk for a bit."
DEADLINE = 5


class InitiativeRoute(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(isolated(self.enterContext(TemporaryDirectory())))
        mind = MentalState()
        mind.mbti.from_dict(bearing.load_soul("sarah")["mbti"])
        mind.needs.thirst = mind.needs.hunger = mind.needs.fatigue = 0
        mind.needs.loneliness = .9
        mind.drives.calculate_all(mind.needs, mind.mbti)
        self.agent = NS(character_id="sarah", inner_world=LiveWorld("sarah", load_home()),
                        soul=NS(mental_state=mind))
        self.speak = self.enterContext(patch.object(tts, "speak", new_callable=AsyncMock))
        self.speak.return_value = True

    def configure(self, *, owner_cli=True, enabled=True):
        section = dict(enabled=True, initiate_speech=enabled)
        if owner_cli:
            section["opening_reply"] = "owner_cli"
        (self.root / "hive_config.json").write_text(json.dumps({"inner_world": section}), encoding="utf-8")

    def payload(self):
        path = self.root / "state" / "sarah" / "conversations.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def assert_no_opening_or_turn(self):
        data = self.payload()
        self.assertNotIn("opening", data)
        self.assertEqual(data.get("people", {}), {})

    def start(self, route, *, owner_cli=True):
        self.configure(owner_cli=owner_cli)
        self.speak.reset_mock()
        with commitment.edit_state("sarah") as state:
            state.pop("initiative", None)
        intent = initiative.choose(self.agent)
        self.assertEqual(intent, "seek_company")
        wording_entered, wording_release = asyncio.Event(), asyncio.Event()

        async def wording(_prompt, *, system_prompt):
            wording_entered.set()
            await wording_release.wait()
            return WORDS

        client = NS(route=route, generate_response=AsyncMock(side_effect=wording))
        task = asyncio.create_task(initiative.express(self.agent, intent, client, DEADLINE * 2))
        return client, task, wording_entered, wording_release

    async def drain(self, task):
        if not task.done():
            task.cancel()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), DEADLINE)

    async def test_route_change_during_wording_never_calls_tts(self):
        for owner_cli in (True, False):
            for route, changed in (("cloud", "unsupported"), ("local", "cloud"), ("cloud", "local")):
                with self.subTest(owner_cli=owner_cli, route=route, changed=changed):
                    client, task, entered, release = self.start(route, owner_cli=owner_cli)
                    try:
                        await asyncio.wait_for(entered.wait(), DEADLINE)
                        client.route = changed
                        release.set()
                        result = await asyncio.wait_for(asyncio.shield(task), DEADLINE)
                        client.generate_response.assert_awaited_once()
                        self.speak.assert_not_called()
                        self.assertIsNone(result)
                        self.assert_no_opening_or_turn()
                    finally:
                        await self.drain(task)

    async def test_pending_tts_is_cancelled_on_route_change_or_speech_revocation(self):
        for route, changed in (("cloud", "unsupported"), ("local", "cloud"), ("cloud", "local"), ("cloud", None)):
            with self.subTest(route=route, changed=changed):
                speaking, cancelled = asyncio.Event(), asyncio.Event()

                async def pending(_words):
                    speaking.set()
                    try:
                        await asyncio.Future()
                    except asyncio.CancelledError:
                        cancelled.set()
                        raise

                self.speak.side_effect = pending
                client, task, entered, release = self.start(route)
                try:
                    await asyncio.wait_for(entered.wait(), DEADLINE)
                    release.set()
                    await asyncio.wait_for(speaking.wait(), DEADLINE)
                    if changed is None:
                        self.configure(enabled=False)
                    else:
                        client.route = changed
                    done, _ = await asyncio.wait({task}, timeout=DEADLINE)
                    self.assertIn(task, done, "initiative left unfinished playback running")
                    self.assertIsNone(task.result())
                    self.assertTrue(cancelled.is_set(), "TTS did not observe cancellation")
                    self.speak.assert_awaited_once_with(WORDS)
                    self.assert_no_opening_or_turn()
                finally:
                    await self.drain(task)

    async def test_same_route_keeps_completed_opening_without_a_turn(self):
        client, task, entered, release = self.start("cloud")
        try:
            await asyncio.wait_for(entered.wait(), DEADLINE)
            release.set()
            self.assertIs(await asyncio.wait_for(asyncio.shield(task), DEADLINE), True)
            client.generate_response.assert_awaited_once()
            self.speak.assert_awaited_once_with(WORDS)
            data = self.payload()
            self.assertEqual(data["opening"]["words"], WORDS)
            self.assertIs(data["opening"]["local"], False)
            self.assertEqual(data["people"], {})
        finally:
            await self.drain(task)
