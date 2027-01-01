# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""LiveWorld finishes the authored letter; the daemon decides and stubs voice and wording.

Saved fixtures set the simulated date/position and then use the world-request door.
Negative fixtures alter that completed record, not the ranking or permission code.
"""
import asyncio
import json
import os
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine
from modules import operator_stop
from modules.audio.tts import tts
from modules.evals.sandbox import isolated
from modules.inner_world import store
from modules.inner_world.choice import RECENT_SECONDS
from modules.inner_world.daemon import MAX_STEP_SECONDS, LiveWorld
from modules.inner_world.home import load_home
from modules.soul.goals import commitment
from modules.soul.mental_state.mental_state import MentalState

ACTION = 'write_letter'
STAGE = 'She sealed a letter to open in a season. It mostly asks about the fox.'
PRIVATE = 'PRIVATE-LOCAL-PATH /tmp/example-private-name'
LINE = 'I sealed a letter to open next season.'


class LivedOpening(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(isolated(self.enterContext(tempfile.TemporaryDirectory())))
        self.enable(True)
        self.mind = MentalState()
        self.mind.mbti.from_dict(dict(mind=85, energy=60))
        self.feel()
        self.home = load_home()
        self.clock = 0.0
        self.speak = self.enterContext(patch.object(tts, 'speak', new_callable=AsyncMock))
        self.word = AsyncMock(return_value=LINE)

    def enable(self, value):
        config = {'inner_world': {'enabled': True, 'initiate_speech': value}}
        (self.root / 'hive_config.json').write_text(json.dumps(config), encoding='utf-8')

    def feel(self, *, boredom=.3, loneliness=.2, hunger=0, thirst=0):
        self.mind.needs.from_dict(dict(boredom=boredom, loneliness=loneliness, hunger=hunger,
                                       thirst=thirst, fatigue=0, bladder=0))
        self.mind.drives.calculate_all(self.mind.needs, self.mind.mbti)

    def live_letter(self, expected=STAGE):
        state = store.initial_state(self.home)
        state['world_seconds'] = 9 * 86400.0
        action = self.home['actions'][ACTION]
        state['position'] = list(action['cell'])
        store.save_state('sarah', state)
        self.world = LiveWorld('sarah', self.home, clock=lambda: self.clock)
        store.ask('sarah', ACTION, says=PRIVATE)
        self.world.tick(self.mind)
        for _ in range(int(action['seconds'] / MAX_STEP_SECONDS)):
            self.clock += MAX_STEP_SECONDS
            self.world.tick(self.mind)
        self.feel()
        row = self.world.life.state['history'][-1]
        self.assertEqual((row['action'], row['succeeded'], row['story']), (ACTION, True, expected))
        self.assertEqual(store.saved('sarah')['history'][-1], row)
        self.assertIn(PRIVATE, row['reason'])
        return row

    def driver(self):
        driver = SarahStateMachine.__new__(SarahStateMachine)
        driver.agent = NS(character_id='sarah', inner_world=self.world, soul=NS(mental_state=self.mind))
        driver.llm_client = NS(generate_response=self.word, route='cloud', is_local=False)
        driver.screen_watcher = NS(maybe_capture=AsyncMock(), granted=False, get_summary=Mock())
        driver.reflection_scheduler = None
        driver.find_reason = Mock(return_value=None)
        driver._goal_focus = Mock(return_value=(None, ''))
        driver.orchestrator_timeout_s = 2
        with patch.dict(os.environ, SARAH_AUTONOMOUS_ROUNDS_PER_HOUR='60'):
            driver._setup_scheduler()
        self.addAsyncCleanup(driver.reflection_scheduler.shutdown)
        return driver

    async def round(self):
        driver = self.driver()
        await driver.StateMachineLogic()
        task = driver.reflection_scheduler._reflection_task
        self.assertIsNotNone(task, 'the daemon must actually start a reflection')
        await asyncio.wait_for(task, 4)
        driver.screen_watcher.get_summary.assert_not_called()
        return driver, driver.reflection_scheduler.get_diagnostics()['reflection_status']

    async def test_lived_story_wins_and_is_reserved_before_wording(self):
        row = self.live_letter()
        saved = self.world.life.state
        saved['facts']['sky'] = {'value': PRIVATE, 'at': row['at']}
        for field in ('label', 'noticed', 'learned'):
            row[field] = PRIVATE
        before = self.mind.needs.to_dict()
        decisions = []

        async def wording(prompt, system_prompt):
            decisions.append(commitment.read_state('sarah')['initiative'])
            return LINE

        self.word.side_effect = wording
        driver, status = await self.round()
        self.assertEqual(status, 'ok')
        self.word.assert_awaited_once()
        event = [ACTION, row['at']]
        self.assertEqual([(d['intent'], d['event'], d['attempted']) for d in decisions],
                         [('share_story', event, [event])])
        self.assertTrue(self.word.await_args.args[0].endswith(STAGE))
        self.assertNotIn(PRIVATE, str(self.word.await_args))
        driver.find_reason.assert_not_called()
        self.speak.assert_awaited_once_with(LINE)
        self.assertEqual(self.mind.needs.to_dict(), before)
        self.assertEqual(len(saved['history']), 1)
        self.assertEqual(saved['last_done'][ACTION], event[1])

    async def test_pressing_needs_or_company_can_win_with_an_eligible_story(self):
        self.live_letter()
        self.feel(hunger=1, thirst=1)
        driver, _ = await self.round()
        driver.find_reason.assert_called_once()
        self.word.assert_not_awaited()
        self.speak.assert_not_awaited()
        self.assertNotIn('initiative', commitment.read_state('sarah'))
        self.feel(boredom=0, loneliness=.95)
        _, status = await self.round()
        self.assertEqual(status, 'ok')
        self.assertEqual(commitment.read_state('sarah')['initiative']['intent'], 'seek_company')
        self.assertNotIn(STAGE, str(self.word.await_args))
        self.speak.assert_awaited_once_with(LINE)

    async def test_invalid_stale_or_planted_history_does_not_reach_wording(self):
        original = self.live_letter().copy()
        state = self.world.life.state
        at = original['at']
        letters = next(story for story in self.home['stories'] if story['id'] == 'letters')
        state['last_done']['make_tea'] = at
        for case, changes, now in (
            ('wrong action, real text', {'action': 'make_tea'}, at),
            ('future', {}, at - 1),
            ('stale', {}, at + RECENT_SECONDS + 1),
            ('wrong timestamp for the action', {'at': at - 1}, at),
            ('failed action', {'succeeded': False}, at),
            ('planted text', {'story': STAGE + ' ' + PRIVATE}, at),
            ('unreached authored stage', {'story': letters['stages'][1]['says']}, at),
        ):
            with self.subTest(case=case):
                state['world_seconds'] = now
                state['history'] = [{**original, **changes}]
                driver, _ = await self.round()
                driver.find_reason.assert_called_once()
                self.word.assert_not_awaited()
                self.speak.assert_not_awaited()
        self.assertNotIn('initiative', commitment.read_state('sarah'))

    async def test_an_actual_custom_stage_does_not_reach_wording(self):
        letters = next(story for story in self.home['stories'] if story['id'] == 'letters')
        letters['stages'][0]['says'] = PRIVATE
        self.live_letter(expected=PRIVATE)
        driver, _ = await self.round()
        driver.find_reason.assert_called_once()
        self.word.assert_not_awaited()
        self.speak.assert_not_awaited()

    async def test_failed_wording_is_not_retried_after_world_and_driver_restart(self):
        row = self.live_letter()
        self.word.side_effect = TimeoutError()
        _, status = await self.round()
        self.assertEqual(status, 'ok')
        self.word.assert_awaited_once()
        self.speak.assert_awaited_once()  # the story's own line
        self.assertEqual(commitment.read_state('sarah')['initiative']['attempted'], [[ACTION, row['at']]])
        # Nearly rested, but the event is still fresh. A cooldown alone cannot explain suppression.
        self.world.life.state['world_seconds'] += RECENT_SECONDS - 60
        self.world.save()
        self.world = LiveWorld('sarah', load_home())
        self.word.side_effect = None
        driver, _ = await self.round()
        driver.find_reason.assert_called_once()
        self.word.assert_awaited_once()
        self.speak.assert_awaited_once()
        self.assertEqual(self.world.life.state['history'], [row])

    async def test_story_attempt_brakes_company_too(self):
        self.live_letter()
        await self.round()
        self.word.assert_awaited_once()
        self.feel(boredom=0, loneliness=.58)
        driver, _ = await self.round()
        driver.find_reason.assert_called_once()
        self.word.assert_awaited_once()
        self.world.life.state['world_seconds'] += RECENT_SECONDS
        _, status = await self.round()
        self.assertEqual(status, 'ok')
        self.assertEqual(commitment.read_state('sarah')['initiative']['intent'], 'seek_company')
        self.assertEqual(self.word.await_count, 2)

    async def test_stop_while_wording(self):
        self.live_letter()

        async def stopped(prompt, system_prompt):
            operator_stop.stop('fixture')
            return LINE

        self.word.side_effect = stopped
        await self.round()
        self.word.assert_awaited_once()
        self.speak.assert_not_awaited()

    async def test_revoke_while_wording(self):
        self.live_letter()

        async def revoked(prompt, system_prompt):
            self.enable(False)
            return LINE

        self.word.side_effect = revoked
        await self.round()
        self.word.assert_awaited_once()
        self.speak.assert_not_awaited()

    async def test_story_is_rechecked_before_voice(self):
        self.live_letter()

        async def stale(prompt, system_prompt):
            self.world.life.state['world_seconds'] += RECENT_SECONDS + 1
            return LINE

        self.word.side_effect = stale
        await self.round()
        self.word.assert_awaited_once()
        self.speak.assert_not_awaited()
