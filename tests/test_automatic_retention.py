"""#87: the daemon drops finished proposals and outdated fact revisions after 90
days, and nothing else. The daemon test runs on the old code too and shows the
old records staying."""
import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agents import baseAgent
from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.semantic_memory import SemanticMemoryStore, get_semantic_store
from modules.soul.action_proposals.action_proposals import get_action_proposal_store


def _days_ago(days):
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="microseconds")


class AutomaticRetention(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for cache in ("modules.memory.semantic_memory._semantic_stores",
                      "modules.soul.action_proposals.action_proposals._proposal_stores"):
            self.enterContext(patch.dict(cache, clear=True))
        self.facts = get_semantic_store("sarah")
        self.proposals = get_action_proposal_store("sarah")

    def old_fact(self, topic, days):
        """A topic whose first value was replaced `days` ago."""
        self.facts.add_fact(topic, "old value", created_at=_days_ago(days + 10))
        self.facts.add_fact(topic, "new value", created_at=_days_ago(days))

    def old_proposal(self, days, status):
        pid = self.proposals.propose("run_command", {"command": "true"}, ttl_seconds=3600)
        with open(self.proposals.storage_path, encoding="utf-8") as stream:
            saved = json.load(stream)
        entry = saved["proposals"][pid]
        entry.update(status=status, created_at=_days_ago(days))
        for change in entry["history"]:
            change["at"] = _days_ago(days)
        with open(self.proposals.storage_path, "w", encoding="utf-8") as stream:
            json.dump(saved, stream)
        return pid

    def values(self):
        with closing(sqlite3.connect(self.facts.storage_path)) as conn:
            return sorted(conn.execute("SELECT topic, value, status FROM facts").fetchall())

    def fill(self):
        self.old_fact("coffee", 100)
        self.old_fact("tea", 80)
        self.facts.add_fact("name", "ancient but true", created_at=_days_ago(400))
        EpisodicMemoryStore("sarah").record("event", "long ago", recorded_at=_days_ago(400))
        self.gone = [self.old_proposal(100, status) for status in ("rejected", "failed", "expired")]
        self.kept = [self.old_proposal(80, "rejected"), self.old_proposal(100, "proposed"),
                     self.old_proposal(100, "executed")]

    def check(self):
        self.assertEqual(self.values(), sorted([
            ("", "", "forgotten"), ("coffee", "new value", "active"),
            ("tea", "old value", "superseded"), ("tea", "new value", "active"),
            ("name", "ancient but true", "active")]))
        left = {pid for pid in self.gone + self.kept if self.proposals.get(pid)}
        self.assertEqual(left, set(self.kept))
        self.assertEqual([e["content"] for e in EpisodicMemoryStore("sarah").retrieve()], ["long ago"])

    def run_daemon_ticks(self, seconds=31):
        ticks = [0]

        async def sleep(_):
            ticks[0] += 1
            if ticks[0] >= seconds:
                raise asyncio.CancelledError
            await real_sleep(0)

        async def run():
            with self.assertRaises(asyncio.CancelledError):
                await baseAgent._tick_loop(agent, Mock(status={}))
            for task in asyncio.all_tasks() - {asyncio.current_task()}:
                await asyncio.wait_for(task, 5)

        real_sleep = asyncio.sleep
        agent = SimpleNamespace(character_id="sarah", currentTask="", soul=Mock(), watchdog=Mock(),
                                stateMachine=Mock(StateMachineLogic=AsyncMock()))
        with patch.object(baseAgent, "_tick_body", AsyncMock()), \
                patch.object(baseAgent, "_check_tool_dispatch", AsyncMock(return_value=("ok", 0))), \
                patch.object(baseAgent, "_watchdog_heartbeat", return_value={}), \
                patch.object(baseAgent, "save_mental_state"), \
                patch.object(baseAgent.asyncio, "sleep", sleep):
            asyncio.run(run())

    def test_the_daemon_drops_only_what_ended_over_90_days_ago(self):
        self.fill()
        self.run_daemon_ticks()
        self.check()

    def test_an_operator_stop_pauses_it(self):
        from modules import operator_stop
        self.fill()
        before = self.values()
        with patch.object(operator_stop, "is_stopped", return_value=True):
            self.run_daemon_ticks()
        self.assertEqual(self.values(), before)

    def test_the_tombstone_says_it_was_automatic(self):
        from modules.retention import sweep
        self.old_fact("coffee", 100)
        self.assertEqual(sweep("sarah"), (0, 1))
        self.assertEqual(sweep("sarah"), (0, 0))
        with closing(sqlite3.connect(self.facts.storage_path)) as conn:
            note = json.loads(conn.execute(
                "SELECT metadata_json FROM facts WHERE status='forgotten'").fetchone()[0])["forgotten"]
        self.assertEqual((note["by"], note["reason"]), ("automatic retention", "older than 90 days"))

    def test_nothing_stored_creates_no_database(self):
        from modules.retention import sweep
        self.assertEqual(sweep("sarah"), (0, 0))
        self.assertFalse(os.path.exists(self.facts.storage_path))

    def test_it_runs_once_a_day_and_survives_a_failure(self):
        from modules.retention import Retention
        now, runs = [0.0], []

        def failing(character_id):
            runs.append(character_id)
            raise OSError("disk")

        async def go():
            retention = Retention("sarah", clock_fn=lambda: now[0])
            for at in (0, 60, 86399, 86400, 86460):
                now[0] = at
                retention.poll()
                await asyncio.wait_for(retention._task, 5)

        with patch("modules.retention.sweep", failing), self.assertLogs("Retention", "WARNING"):
            asyncio.run(go())
        self.assertEqual(runs, ["sarah", "sarah"])

    def test_the_operator_command_still_signs_as_the_operator(self):
        self.old_fact("coffee", 100)
        SemanticMemoryStore("sarah").forget_old_revisions(_days_ago(90), "expired")
        with closing(sqlite3.connect(self.facts.storage_path)) as conn:
            raw = conn.execute("SELECT metadata_json FROM facts WHERE status='forgotten'").fetchone()[0]
        self.assertEqual(json.loads(raw)["forgotten"]["by"], "operator")


if __name__ == "__main__":
    unittest.main()
