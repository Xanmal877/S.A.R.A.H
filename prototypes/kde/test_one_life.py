# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#175/#177: the reflection slot and paced body share one live mind per case.

Drive the daemon's cognitive and home doors without starting the daemon. The
host supplies opportunities and receipts, not decisions. Compare fresh homes
with the same walk and stretch offers so prior visits can't bias the choice.
"""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine
from modules.audio.tts import tts
from modules.evals.sandbox import isolated
from modules.inner_world import store
from modules.inner_world.choice import THRESHOLD
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.memory import conversation
from modules.reflection import initiative, reasons
from modules.soul import bearing
from modules.soul.goals import commitment
from modules.soul.mental_state.mental_state import MentalState
from prototypes.kde import presence, test_cadence as cadence

CHARACTER = 'sarah'
LINE = 'I could use a little company.'
DESKTOP = 'SYNTHETIC-DESKTOP-WINDOW-43'
COMPANY = 'seek_company'
WAIT = 5


class OneLife(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(home), SARAH_STATE_DIR=str(home / 'unused')))
        self.root = self.enterContext(isolated(home / 'state'))
        self.opt_in(True)
        self.now = 0
        self.world = LiveWorld(CHARACTER, load_home(), clock=lambda: self.now)
        self.state = self.world.life.state
        self.speak = self.enterContext(patch.object(tts, 'speak', new_callable=AsyncMock, return_value=True))
        self.word = AsyncMock(side_effect=self.wording)
        self.entered, self.release, self.returned = (asyncio.Event() for _ in range(3))
        self.reserved = None

    def opt_in(self, value):
        config = {'node_name': 'one-life-test', 'inner_world': {'enabled': True, 'initiate_speech': value}}
        (self.root / 'hive_config.json').write_text(json.dumps(config), encoding='utf-8')

    def start(self, loneliness):
        self.mind = MentalState()
        self.mind.mbti.from_dict(bearing.load_soul(CHARACTER)['mbti'])
        self.mind.needs.from_dict(dict(hunger=0, thirst=0, bladder=0, fatigue=.2,
                                       boredom=.4, loneliness=loneliness))
        self.mind.drives.from_dict(dict(effort=1., wonder=0.))
        self.mind.drives.calculate_all(self.mind.needs, self.mind.mbti)
        self.body = cadence.RenderPeer()
        self.session = presence.PacedMotionSession(self.world.life, self.mind, self.body.send,
                                                   cancel=self.body.cancel, sleep=self.body.sleep,
                                                   clock=self.world.clock)
        self.world.attach_session(self.session)
        self.addAsyncCleanup(self.close_session)
        self.session.set_walkway(True)
        self.session.set_stretch(True)
        self.world.tick(self.mind)  # Seed the real home clock; no elapsed life yet.
        self.driver = SarahStateMachine.__new__(SarahStateMachine)
        self.driver.agent = NS(character_id=CHARACTER, inner_world=self.world, soul=NS(mental_state=self.mind))
        self.driver.llm_client = NS(generate_response=self.word, route='cloud', is_local=False, api_type='fixture')
        self.driver.screen_watcher = NS(maybe_capture=AsyncMock(), granted=False,
                                       get_summary=Mock(return_value=DESKTOP))
        self.driver.reflection_scheduler = None
        self.driver.find_reason = Mock(return_value=None)
        self.driver._goal_focus = Mock(return_value=(None, ''))
        self.driver.orchestrator_timeout_s = WAIT
        with patch.dict(os.environ, SARAH_AUTONOMOUS_ROUNDS_PER_HOUR='60'):
            self.driver._setup_scheduler()
        self.scheduler = self.driver.reflection_scheduler
        self.scheduler.clock_fn = self.world.clock
        self.addAsyncCleanup(self.close_scheduler)
        self.assertEqual(self.body.calls, [])
        self.assert_offers()
        self.assertTrue(initiative._allowed(self.driver.agent))

    async def close_session(self):
        self.world.detach_session()
        await asyncio.wait_for(self.session.aclose(), WAIT)

    async def close_scheduler(self):
        self.release.set()
        await asyncio.wait_for(self.scheduler.shutdown(), WAIT)

    def advance(self, seconds=1):
        for _ in range(seconds):
            self.now += 1
            self.world.tick(self.mind)
            self.assertFalse(self.world.broken)

    def assert_offers(self):
        ranked = {row['id']: row for row in self.world.life.rank(self.mind)}
        for name in (cadence.WALK, cadence.STRETCH):
            self.assertIsNone(ranked[name]['blocked'], name)
            self.assertGreaterEqual(ranked[name]['pull'], THRESHOLD, name)

    async def reflect(self):
        await asyncio.wait_for(self.driver.StateMachineLogic(), WAIT)
        self.assertEqual(self.driver.scheduler_status, 'ok')
        self.assertEqual(self.scheduler.get_diagnostics()['reflection_calls'], 1)
        task = self.scheduler._reflection_task
        self.assertIsNotNone(task, 'a real reflection slot must run')
        return task

    async def wording(self, prompt, *, system_prompt):
        self.reserved = commitment.read_state(CHARACTER).get('initiative')
        self.entered.set()
        await asyncio.wait_for(self.release.wait(), WAIT)
        self.returned.set()
        return LINE

    async def company_slot(self):
        self.start(.95)
        task = await self.reflect()
        await asyncio.wait_for(self.entered.wait(), WAIT)
        self.assertFalse(task.done(), 'wording must still be in flight')
        self.assertIsNotNone(self.reserved, 'intent must already be on disk at provider entry')
        self.assertEqual((self.reserved['intent'], self.reserved['at']), (COMPANY, self.state['world_seconds']))
        self.assertTrue(self.reserved['active'])
        self.speak.assert_not_called()
        return task

    def assert_private_opening(self):
        self.word.assert_awaited_once()
        self.assertTrue(self.returned.is_set(), 'the provider must have returned a usable line')
        self.driver.find_reason.assert_not_called()
        self.driver.screen_watcher.get_summary.assert_not_called()
        wording = str(self.word.await_args)
        self.assertIn('Nobody has spoken first.', wording)
        for private in (DESKTOP, 'walkway', 'stretch_space', 'across the desktop', 'stretch on the desktop'):
            self.assertNotIn(private, wording)
        self.assertIsNone(self.state['asked'])
        self.assertEqual(conversation.recent_turns(CHARACTER, conversation.OWNER_PERSON_ID), [])

    async def test_walk_beats_an_available_opening_without_wording_or_tts(self):
        self.start(.42)
        rows = {row['id']: row for row in self.world.life.rank(self.mind, opportunity=initiative.COMPANY)}
        self.assertGreaterEqual(rows[COMPANY]['pull'], THRESHOLD)
        self.assertLess(rows[COMPANY]['pull'], rows[cadence.WALK]['pull'])
        await asyncio.wait_for(await self.reflect(), WAIT)
        self.assertEqual(self.scheduler.get_diagnostics()['reflection_status'], reasons.NOTHING)
        self.assertNotIn('initiative', commitment.read_state(CHARACTER))

        self.advance()
        self.assertEqual(self.state['decision']['action'], cadence.WALK)
        await asyncio.wait_for(self.body.departed.wait(), WAIT)
        self.assertEqual(self.state['history'], [], 'receipts alone are not a home outcome')
        self.advance(5)
        visit = self.body.calls[0][1]['id']
        frames = [('walk', {'id': visit, 'step': step}) for step in range(49)]
        self.assertEqual(self.body.calls, [*frames, ('leave', {'id': visit})])
        self.assertEqual(self.body.painted, list(range(49)))
        self.assertFalse(self.body.visible)
        self.assertEqual(self.body.cancelled, [])
        history = store.saved(CHARACTER)['history']
        self.assertEqual([(row['action'], row['succeeded']) for row in history], [(cadence.WALK, True)])
        self.assertIsNone(self.state['asked'])
        self.word.assert_not_called()
        self.speak.assert_not_called()

    async def test_company_beats_the_same_offers_without_driving_the_body(self):
        task = await self.company_slot()
        needs = self.mind.needs.to_dict()
        self.release.set()
        # Stay between home ticks to attribute any transport traffic to this round, not to movement.
        await asyncio.wait_for(task, WAIT)
        self.assertEqual(self.scheduler.get_diagnostics()['reflection_status'], 'ok')
        self.speak.assert_awaited_once_with(LINE)
        self.assert_private_opening()
        self.assertEqual(self.mind.needs.to_dict(), needs)
        self.assertEqual((self.body.calls, self.body.cancelled), ([], []))
        self.assertIsNone(self.state['activity'])
        self.assertEqual(self.state['history'], [])
        self.assert_offers()

    async def test_withdrawal_drops_gated_words_without_stopping_home(self):
        task = await self.company_slot()
        self.opt_in(False)
        before = self.state['world_seconds']
        self.advance()
        self.assertEqual(self.state['world_seconds'], before + 1)
        self.assertFalse(task.done(), 'the clock advanced while wording was still gated')
        self.assert_offers()
        self.release.set()
        await asyncio.wait_for(task, WAIT)
        self.speak.assert_not_called()
        self.assert_private_opening()
        self.advance()
        self.assertEqual(self.state['world_seconds'], before + 2)
        self.assert_offers()
