"""The bodies the existing settings give a character. The bridge and robot registries replace
these entries with the live ones."""
import logging

from modules.bodies import registry as bodies
from modules.bodies.registry import CHAT, HOME, ROBOT, SCREEN, VOICE, Body

DAEMON_CHARACTER = "sarah"  # voice, the robot and the simulated home are started for her only

logger = logging.getLogger("bodies")


def _screen(character):
    from modules.avatar.avatar_bridge import AVATAR_PORTS

    port = AVATAR_PORTS.get(character)
    return None if port is None else Body(character, SCREEN, at=("tcp", port))


def _home(character):
    from modules.inner_world.config import inner_world_enabled

    if character != DAEMON_CHARACTER or not inner_world_enabled():
        return None
    return Body(character, HOME, real=False, there=lambda: True)


def _robot(character):
    from modules.robotics.config import load_robotics_config

    config = load_robotics_config()
    if character != DAEMON_CHARACTER or not config.get("enabled"):
        return None
    hardware = config.get("mode") == "hardware"
    return Body(character, ROBOT, real=hardware, at=("serial", config.get("port")) if hardware else None)


def _voice(character):
    return Body(character, VOICE) if character == DAEMON_CHARACTER else None


def _chat(character):
    return Body(character, CHAT, there=lambda: True)


SOURCES = (_screen, _home, _robot, _voice, _chat)


def start(character: str, into: bodies.Registry = bodies.registry) -> bodies.Registry:
    for source in SOURCES:
        try:
            body = source(character)
            if body is not None:
                into.claim(body)
        except bodies.BodyTaken as refused:
            logger.warning("%s", refused)
    return into
