"""Real scheduling with synthetic frames and replies only."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from mainAgent import SarahStateMachine
from modules.perception import ScreenWatcher
from modules.watchdog import Watchdog, recent_core_tick


class AutonomousHealth(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 200
        self.agent = Mock(character_id='sarah', characterName='Sarah', currentTask='fixture',
                          isProcessingState=False, robotics_runtime=None)
        self.machine = m = SarahStateMachine.__new__(SarahStateMachine)
        self.agent.stateMachine = m
        m.agent = self.agent
        m.hive_core = None
        m.observation_module = Mock()
        m.llm_client = Mock()
        m.orchestrator_timeout_s = 1
        self.persist = m._persist_autonomous_reflection = Mock()
        self.vision = AsyncMock(return_value='fixture description')
        self.watcher = m.screen_watcher = ScreenWatcher(
            Mock(is_local=True, describe_image=self.vision), clock_fn=lambda: self.now)
        self.capture = self.watcher._capture_and_encode_sync = Mock(return_value='image')
        self.watcher._frame_signature = lambda image_b64: image_b64
        m.reflection_scheduler = None
        m._setup_scheduler()
        self.scheduler = getattr(m, 'reflection_scheduler')
        self.scheduler.clock_fn = lambda: self.now
        self.addAsyncCleanup(self.scheduler.shutdown)
        self.enterContext(patch('modules.context.assemble_autonomous_context', return_value='fixture'))
        self.enterContext(patch('modules.soul.goals.goal_selection.select_goal', return_value=None))
        factory = self.enterContext(patch('modules.tools.tool_orchestrator.ToolOrchestrator'))
        self.request = factory.return_value.process_request = AsyncMock(return_value='suggestion')

    async def step(self):
        await self.machine.StateMachineLogic()
        await asyncio.wait_for(self.scheduler._reflection_task, timeout=2)
        return self.scheduler.get_diagnostics()

    async def test_bad_replies_never_become_suggestions_and_recovery_deduplicates(self):
        for reply in ('Error: Model request failed. Check the local inference route.',
                      'Error: Invalid structured model response.', '  ', TimeoutError(),
                      RuntimeError('fixture')):
            with self.subTest(reply=reply):
                self.request.side_effect = [reply]
                diag = await self.step()
                self.now += 60
                self.assertEqual(diag['cache_size'], 0)
                self.persist.assert_not_called()
                self.assertEqual(diag.get('reflection_status'), 'failed')
        self.request.side_effect = None
        for _ in range(2):
            diag = await self.step()
            self.now += 60
            self.assertEqual(diag.get('reflection_status'), 'ok')
        self.persist.assert_called_once_with('suggestion', None)

    async def test_failed_frame_retried_only_when_due_then_unchanged_is_healthy(self):
        self.vision.side_effect = ['Error: unavailable', 'new description']
        failed = await self.step()
        self.now += 1
        gated = await self.step()
        self.assertEqual(self.vision.await_count, 1)
        self.now += 59
        recovered = await self.step()
        self.assertEqual(self.vision.await_count, 2)
        self.now += 60
        unchanged = await self.step()
        self.assertEqual(self.vision.await_count, 2)
        self.assertEqual([d.get('perception_status') for d in (failed, gated, recovered, unchanged)],
                         ['failed', 'failed', 'ok', 'ok'])
        self.assertEqual(failed['reflection_status'], 'ok')

    async def test_capture_loss_does_not_present_old_screen_as_current(self):
        await self.step()
        self.assertIn('fixture description', self.watcher.get_summary())
        self.now += 60
        self.capture.return_value = ''
        diag = await self.step()
        self.assertNotIn('fixture description', self.watcher.get_summary())
        self.assertEqual(diag.get('perception_status'), 'failed')
        self.assertEqual(diag['reflection_status'], 'ok')

    async def test_core_tick_with_failed_components_is_visible_on_disk(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(tmp) / 'heartbeat.json'
        self.agent.watchdog = Watchdog(heartbeat_path=str(path), heartbeat_interval_s=0)
        for fn in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                   '_start_robotics', '_stop_robotics'):
            setattr(self.agent, fn, AsyncMock())
        self.capture.return_value = ''
        self.request.return_value = 'Error: private fixture'
        ticks = []

        async def after_tick(seconds):
            ticks.append(json.loads(path.read_text()))
            if len(ticks) == 2:
                raise asyncio.CancelledError
            await asyncio.wait_for(self.scheduler._reflection_task, timeout=2)
            self.now += 1

        with patch.dict(os.environ, SARAH_WATCHDOG='off'), patch('agents.baseAgent.save_mental_state'), \
                patch('agents.baseAgent.asyncio.sleep', after_tick), self.assertRaises(asyncio.CancelledError):
            await BaseCharacter.Run(self.agent)
        self.assertTrue(recent_core_tick(os.getpid(), str(path)))
        self.assertTrue(ticks[0]['reflection_in_flight'])
        self.assertEqual(ticks[0].get('reflection_status'), 'unknown')
        self.assertFalse(ticks[1]['reflection_in_flight'])
        self.assertEqual(ticks[1]['reflection_status'], 'failed')
        self.assertEqual(ticks[1]['perception_status'], 'failed')
        self.assertNotIn('private fixture', path.read_text())
