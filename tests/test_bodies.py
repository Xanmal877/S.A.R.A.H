"""One registry of her bodies, each with one owner (#137)."""
import unittest
from unittest.mock import patch

from modules.bodies import Body, Registry, start
from modules.bodies.registry import CHAT, HOME, ROBOT, SCREEN, VOICE


def settings(character, *, home=False, robot=None):
    with patch("modules.inner_world.config.inner_world_enabled", return_value=home), \
            patch("modules.robotics.config.load_robotics_config", return_value=robot or {"enabled": False}):
        return start(character, Registry()).of(character)


class FromSettings(unittest.TestCase):
    def test_sarah_has_what_the_settings_give(self):
        found = {b.kind: b for b in settings("sarah", home=True, robot={"enabled": True, "mode": "sim"})}
        self.assertEqual(set(found), {SCREEN, HOME, ROBOT, VOICE, CHAT})
        self.assertEqual((found[HOME].real, found[ROBOT].real, found[SCREEN].real), (False, False, True))
        self.assertTrue(found[CHAT].there())
        self.assertIsNone(found[SCREEN].there())

    def test_others_get_only_their_own(self):
        self.assertEqual({b.kind for b in settings("tama", home=True)}, {SCREEN, CHAT})
        self.assertEqual({b.kind for b in settings("saki", home=True)}, {CHAT})

    def test_the_port_is_not_the_identity_and_is_not_shown(self):
        hardware = {"enabled": True, "mode": "hardware", "port": "/dev/fake7"}
        for body in settings("sarah", robot=hardware):
            shown = f"{body!r} {body.body_id} {body.can}"
            self.assertNotIn("fake7", shown)
            self.assertNotIn("8792", shown)


class OneOwner(unittest.TestCase):
    def test_a_second_claim_is_refused_in_a_plain_line(self):
        registry = Registry()
        registry.claim(Body("tama", SCREEN, at=("tcp", 1)))
        with self.assertRaisesRegex(ValueError, "^Sarah cannot take that screen avatar: it is Tama's body.$"):
            registry.claim(Body("sarah", SCREEN, at=("tcp", 1)))
        self.assertEqual(registry.of("sarah"), [])
        self.assertEqual(len(registry.of("tama")), 1)


if __name__ == "__main__":
    unittest.main()
