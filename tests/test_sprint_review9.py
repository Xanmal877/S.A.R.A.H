"""The third independent look at AUTO-05 (#170)."""
import unittest
from datetime import datetime
from unittest.mock import patch

from modules.memory import conversation
from modules.soul.goals import roots
from test_worthwhile_rounds import Rounds

NOW = datetime(2027, 1, 4, 9, 0)
T = 1_800_000_000.0


class WorkThatHappened(Rounds):
    async def effort_after(self, *replies, **kwargs):
        machine = self.machine(*replies)
        self.seen = {"service-failed": {"quill.service": {}}}
        if kwargs:
            self.asked.configure_mock(**kwargs)
        self.assertGreater(await self.ticks(machine, 3), 0)
        return machine.agent.soul.mental_state.drives.effort

    async def test_a_model_that_does_not_answer_is_not_work(self):
        self.assertEqual(await self.effort_after(side_effect=None, return_value="Error: route is down"), 0.0)

    async def test_an_answered_round_is_work(self):
        self.assertGreater(await self.effort_after("The unit stopped at noon."), 0.0)


class TalkAndClock(Rounds):
    def setUp(self):
        super().setUp()
        self.wall = T
        self.enterContext(patch.object(conversation, "now", lambda: self.wall))
        self.mind = self.machine().agent.soul.mental_state

    def talk(self, at):
        """He says something at this wall time; what her wish for company lost by it."""
        self.wall = at
        conversation.record_turn("sarah", "local:operator", "hello", "hi")
        return self.look(at)

    def look(self, at):
        self.wall, self.mind.drives.social_need = at, 0.85
        roots.tend("sarah", self.mind, now=NOW)
        return round(0.85 - self.mind.drives.social_need, 2)

    def test_a_talk_after_the_clock_was_set_back_still_counts(self):
        self.assertEqual(self.talk(T + 30 * 86400), 0.2)
        self.assertEqual(self.talk(T), 0.2)
        self.assertEqual(self.look(T + 60), 0.0)

    def test_a_record_from_the_future_neither_counts_nor_blocks(self):
        self.wall = T + 30 * 86400
        conversation.record_turn("sarah", "local:operator", "hello", "hi")
        self.assertEqual(self.look(T), 0.0)
        self.assertEqual(self.talk(T + 60), 0.2)
        self.assertEqual(self.look(T + 120), 0.0)


if __name__ == "__main__":
    unittest.main()
