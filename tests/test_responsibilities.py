"""Only a responsibility he configured goes before everything (#184)."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from modules.doctor import setup
from modules.hive import config as hive_config
from modules.reflection import reasons
from modules.soul.goals import cancel, commitment, wants
from tests.test_wants import Case

SERVICE = "web.service"


class ResponsibilityTests(Case):
    def setUp(self):
        super().setUp()
        self.config = Path(os.environ["HOME"]) / "hive_config.json"
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", str(self.config)))

    def configure(self, *listed):
        self.config.write_text(json.dumps({"responsibilities": list(listed)}), encoding="utf-8")

    def saw(self):
        with commitment.edit_state("sarah") as state:
            state["events"] = {f"service-failed|{SERVICE}": False}

    def goals(self):
        urgent = self.add("Find out why it failed", priority=1, origin="self",
                          cause={"kind": "service-failed", "subject": SERVICE})
        liked = self.add("Study the moon", priority=5, origin="self")
        return urgent, liked

    def test_a_listed_one_goes_first_and_an_unlisted_one_does_not(self):
        urgent, other = self.goals()
        self.assertEqual(self.choose(), other)
        self.configure(f"service-failed:{SERVICE}")
        self.assertEqual(self.choose(), urgent)

    def test_it_goes_first_when_the_days_pot_is_empty(self):
        self.saw()
        commitment.spend("sarah", wants.RULES["pot"])
        self.assertEqual(reasons.decide("sarah", None, True).kind, "free")  # needs no tool
        self.configure("service-failed")
        self.assertEqual(reasons.decide("sarah", None, True).kind, "event")

    def test_it_stops_a_running_round_and_an_unlisted_one_does_not(self):
        seen = lambda _: {"service-failed": {SERVICE: {}}}
        guard = cancel.Guard("sarah", observe=seen)
        guard.looked -= cancel.LOOK_S
        self.assertIsNone(guard.reason())
        self.configure("service-failed")
        guard.looked -= cancel.LOOK_S
        self.assertEqual(guard.reason(), "a responsibility he configured came up")

    def test_none_are_configured_by_default_and_the_doctor_knows_the_kinds(self):
        self.assertFalse(wants.responsibility("service-failed", SERVICE))
        check = setup.SCHEMA["responsibilities"][0]
        self.assertTrue(check(["disk-low", "deadline-near:game"]))
        self.assertFalse(check(["fire"]))


if __name__ == "__main__":
    unittest.main()
