"""The one registry of her bodies. A new body, a lost one or a change of body never changes
who she is: goals, memories and mood are kept by character, not here."""
from modules.bodies.model import CHAT, HOME, ROBOT, SCREEN, VOICE, Body, BodyTaken, Registry, registry
from modules.bodies.settings import start

__all__ = ["CHAT", "HOME", "ROBOT", "SCREEN", "VOICE", "Body", "BodyTaken", "Registry",
           "registry", "start"]
