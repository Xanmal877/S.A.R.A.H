import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules import operator_stop
from modules.robotics import RoboticsRuntime


class _Controller:
    def __init__(self):
        self.stops = self.actions = 0
        self.body_intent = None

    def safe_stop(self):
        self.stops += 1
        return True

    def execute_action(self, delta):
        self.actions += 1


class StopHaltsTheBody(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))

    def test_simulated_body_idles_and_stays_idle_after_resume(self):
        runtime = RoboticsRuntime("test", {"enabled": True, "mode": "sim"})
        asyncio.run(runtime.start())
        runtime.intent.desired_action = "move_forward"
        start = runtime.state.position
        operator_stop.stop("test")
        asyncio.run(runtime.tick())
        self.assertEqual(runtime.state.position, start)
        self.assertEqual(runtime.intent.desired_action, "idle")
        operator_stop.resume()
        asyncio.run(runtime.tick())
        self.assertEqual(runtime.state.position, start)

    def test_hardware_is_safe_stopped_once_and_not_driven(self):
        runtime = RoboticsRuntime("test", {"enabled": True, "mode": "hardware"})
        controller = runtime._controller = _Controller()
        operator_stop.stop("test")
        for _ in range(3):
            asyncio.run(runtime.tick())
        self.assertEqual((controller.stops, controller.actions), (1, 0))
        operator_stop.resume()
        asyncio.run(runtime.tick())
        self.assertEqual((controller.stops, controller.actions), (1, 1))
        self.assertEqual(controller.body_intent.desired_action, "idle")


class RecallShowsFactSource(unittest.TestCase):
    def test_soul_recall_returns_source_kind(self):
        try:
            import sarah_soul_mcp
        except ImportError:
            self.skipTest("MCP SDK not installed")
        from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        _clear_semantic_store_cache()
        self.addCleanup(_clear_semantic_store_cache)
        get_semantic_store("sarah").add_fact("drink", "likes green tea", source_kind="user_stated")

        class Identity:
            def to_dict(self, require_persisted):
                return {}

        facts = sarah_soul_mcp.recall(Identity(), {"query": "green tea"})["facts"]
        self.assertEqual([(f["value"], f["source_kind"]) for f in facts],
                         [("likes green tea", "user_stated")])


if __name__ == "__main__":
    unittest.main()
