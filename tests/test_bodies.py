"""One registry of her bodies, each with one owner (#137)."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from modules.avatar import AvatarBridge, get_bridge, register_bridge
from modules.avatar.avatar_tools import avatar_say
from modules.bodies import Body, Registry, registry, start
from modules.bodies.model import CHAT, HOME, ROBOT, SCREEN, VOICE
from modules.context import character_scope
from modules.observationModule import ObservationModule
from modules.robotics import RoboticsRuntime, get_runtime, register_runtime


class FakeWriter:
    def __init__(self):
        self.sent = []

    def write(self, data):
        self.sent.append(data)

    async def drain(self):
        pass

    def close(self):
        pass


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


class Live(unittest.TestCase):
    def setUp(self):
        registry.clear()
        for table in ("modules.avatar.avatar_bridge._bridges", "modules.robotics.runtime._runtimes"):
            self.enterContext(patch.dict(table, {}, clear=True))
        self.addCleanup(registry.clear)


class LiveRegistries(Live):
    def test_bridge_and_robot_register_and_leave(self):
        bridge = AvatarBridge("sarah", port=0)
        robot = RoboticsRuntime("sarah", {"enabled": True, "mode": "sim"})
        asyncio.run(robot.start())
        self.assertTrue(register_bridge("sarah", bridge))
        self.assertTrue(register_runtime("sarah", robot))
        found = {b.kind: b for b in registry.of("sarah")}
        self.assertEqual((found[SCREEN].there(), found[ROBOT].there(), found[ROBOT].real), (False, True, False))
        asyncio.run(bridge.stop())
        asyncio.run(robot.close())
        self.assertEqual(registry.of("sarah"), [])

    def test_a_replaced_bridge_does_not_take_the_new_one_away(self):
        old, new = AvatarBridge("sarah", port=0), AvatarBridge("sarah", port=0)
        register_bridge("sarah", old)
        register_bridge("sarah", new)
        asyncio.run(old.stop())
        self.assertIs(get_bridge("sarah"), new)
        self.assertEqual([b.holder for b in registry.of("sarah")], [new])


class NobodyElsesBody(Live):
    """A body of one character never answers for another."""

    def check(self, owner, other):
        robot = RoboticsRuntime(owner, {"enabled": True, "mode": "sim"})
        asyncio.run(robot.start())
        bridge = AvatarBridge(owner, port=0)
        bridge._writer = FakeWriter()
        register_bridge(owner, bridge)
        register_runtime(owner, robot)
        with self.assertLogs(level="WARNING") as logs:
            self.assertFalse(register_bridge(other, bridge))
            self.assertFalse(register_runtime(other, robot))
        self.assertIn(f"{other.capitalize()} cannot take that robot: it is {owner.capitalize()}'s body.",
                      "\n".join(logs.output))
        self.assertEqual((get_bridge(other), get_runtime(other), registry.of(other)), (None, None, []))
        self.assertIsNone(ObservationModule()._body_state(SimpleNamespace(character_id=other)))
        with character_scope(other, None):
            self.assertIn("No avatar bridge", asyncio.run(avatar_say("hello")))
        self.assertEqual(bridge._writer.sent, [])
        with character_scope(owner, None):
            self.assertIn("Sent", asyncio.run(avatar_say("hello")))

    def test_tamas_body_never_answers_for_sarah(self):
        self.check("tama", "sarah")

    def test_sakis_body_never_answers_for_sarah(self):
        self.check("saki", "sarah")

    def test_sarahs_body_never_answers_for_tama(self):
        self.check("sarah", "tama")

    def test_sarahs_body_never_answers_for_saki(self):
        self.check("sarah", "saki")

    def test_one_address_has_one_owner(self):
        register_bridge("tama", AvatarBridge("tama", port=45999))
        with self.assertLogs(level="WARNING"):
            self.assertFalse(register_bridge("saki", AvatarBridge("saki", port=45999)))
        self.assertIsNone(get_bridge("saki"))


if __name__ == "__main__":
    unittest.main()
