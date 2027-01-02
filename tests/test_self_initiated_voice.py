# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""A daemon round with no caller, chat, screen, microphone, tools or live providers."""
import asyncio
import json
import os
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine
from modules import operator_stop, quiet_hours
from modules.audio.tts import tts
from modules.evals.sandbox import isolated
from modules.inner_world.daemon import LiveWorld
from modules.inner_world.home import load_home
from modules.soul import bearing
from modules.soul.goals import commitment
from modules.soul.mental_state.mental_state import MentalState


class FirstWord(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(isolated(self.enterContext(tempfile.TemporaryDirectory())))
        self.enable(True)
        self.mind = MentalState()
        self.mind.mbti.from_dict(bearing.load_soul('sarah')['mbti'])
        self.mind.needs.thirst = self.mind.needs.hunger = self.mind.needs.fatigue = 0
        self.feel(.9)
        self.world = LiveWorld('sarah', load_home())
        self.speak = self.enterContext(patch.object(tts, 'speak', new_callable=AsyncMock))
        self.word = AsyncMock(return_value='A line from the wording stub.')
        self.driver = self.machine()

    def enable(self, value):
        section = dict(enabled=True, initiate_speech=value)
        (self.root / 'hive_config.json').write_text(json.dumps({'inner_world': section}))

    def feel(self, loneliness):
        self.mind.needs.loneliness = loneliness
        self.mind.drives.calculate_all(self.mind.needs, self.mind.mbti)

    def machine(self, budget='60'):
        driver = SarahStateMachine.__new__(SarahStateMachine)
        driver.agent = NS(character_id='sarah', inner_world=self.world, soul=NS(mental_state=self.mind))
        driver.llm_client = NS(generate_response=self.word, route='cloud', is_local=False)
        driver.screen_watcher = NS(maybe_capture=AsyncMock(), granted=False, get_summary=Mock())
        driver.reflection_scheduler = None
        driver.find_reason = Mock(return_value=None)
        driver._goal_focus = Mock(return_value=(None, ''))
        driver.orchestrator_timeout_s = 2
        with patch.dict(os.environ, SARAH_AUTONOMOUS_ROUNDS_PER_HOUR=budget):
            driver._setup_scheduler()
        self.addAsyncCleanup(driver.reflection_scheduler.shutdown)
        return driver

    async def tick(self, driver):
        await driver.StateMachineLogic()
        task = driver.reflection_scheduler._reflection_task
        if task:
            await asyncio.wait_for(task, 4)

    async def test_she_starts_without_a_caller_then_does_not_repeat_on_restart(self):
        before = self.mind.needs.to_dict()
        self.world.life.state['facts']['sky'] = {'value': 'PRIVATE-WINDOW', 'at': 0}
        seen = []

        async def wording(prompt, system_prompt):
            seen.append(commitment.read_state('sarah')['initiative']['intent'])
            return 'A line from the wording stub.'

        self.word.side_effect = wording
        await self.tick(self.driver)
        self.word.assert_awaited_once()
        self.assertEqual(seen, ['seek_company'])
        self.assertNotIn('PRIVATE-WINDOW', str(self.word.await_args))
        self.assertNotIn('helpful AI assistant', str(self.word.await_args))
        self.driver.screen_watcher.get_summary.assert_not_called()
        self.driver._goal_focus.assert_not_called()
        self.speak.assert_awaited_once_with('A line from the wording stub.')
        self.assertEqual(before, self.mind.needs.to_dict())
        self.assertFalse(self.world.life.state['history'])
        self.world = LiveWorld('sarah', load_home())
        await self.tick(self.machine())
        self.word.assert_awaited_once()
        self.speak.assert_awaited_once()

    async def test_other_interests_can_win_even_when_contact_is_possible(self):
        self.mind.needs.thirst = self.mind.needs.hunger = 1
        self.feel(.9)
        await self.tick(self.driver)
        self.driver.find_reason.assert_called_once()
        self.word.assert_not_awaited()
        self.speak.assert_not_awaited()
        self.mind.needs.thirst = self.mind.needs.hunger = 0
        self.feel(0)
        await self.tick(self.machine())
        self.word.assert_not_awaited()
        self.feel(.9)
        await self.tick(self.machine())
        self.speak.assert_awaited_once()

    async def test_permission_budgets_and_stop_are_not_desire(self):
        await self.tick(self.machine('0'))
        self.enable('true')
        await self.tick(self.driver)
        self.enable(True)
        self.world.life.state['paused'] = True
        await self.tick(self.machine())
        self.world.life.state['paused'] = False
        quiet_hours.focus_on()
        await self.tick(self.machine())
        quiet_hours.focus_off()
        operator_stop.stop('fixture')
        await self.tick(self.machine())
        self.word.assert_not_awaited()
        self.speak.assert_not_awaited()
        operator_stop.resume()
        await self.tick(self.machine())
        self.speak.assert_awaited_once()

    async def test_stop_while_wording_discards_the_line(self):
        async def interrupted(*args, **kwargs):
            operator_stop.stop('fixture')
            return 'Stale words'
        self.word.side_effect = interrupted
        await self.tick(self.driver)
        self.word.assert_awaited_once()
        self.speak.assert_not_awaited()

    async def test_revocation_while_wording_discards_the_line(self):
        async def revoked(*args, **kwargs):
            self.enable(False)
            return 'Stale words'
        self.word.side_effect = revoked
        await self.tick(self.driver)
        self.word.assert_awaited_once()
        self.speak.assert_not_awaited()

    async def test_no_tool_decision_or_fallback_after_bad_wording(self):
        self.word.return_value = '{"tool":"run_command","args":{}}'
        await self.tick(self.driver)
        self.word.assert_awaited_once()
        self.speak.assert_not_awaited()
        self.driver.find_reason.assert_not_called()
        self.assertEqual(self.mind.needs.loneliness, .9)

    async def test_a_usage_pause_leaves_her_own_line_and_asks_no_model(self):
        with patch('modules.usage.held', return_value='limit'):
            await self.tick(self.driver)
        self.word.assert_not_awaited()
        self.speak.assert_awaited_once()

    async def test_model_failure_does_not_cause_a_retry_or_imagined_company(self):
        self.word.side_effect = TimeoutError()
        await self.tick(self.driver)
        await self.tick(self.machine())
        self.word.assert_awaited_once()
        self.speak.assert_awaited_once()  # her own line
        self.assertFalse(self.world.life.state['history'])
