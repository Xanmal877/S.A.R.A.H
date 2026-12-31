"""The third independent look at AUTO-05 (#170)."""
import unittest

from test_worthwhile_rounds import Rounds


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


if __name__ == "__main__":
    unittest.main()
