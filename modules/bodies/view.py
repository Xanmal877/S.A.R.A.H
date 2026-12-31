"""Her bodies in words, for the operator. Read-only: it opens no port and connects to nothing."""
from modules.bodies.model import Body, Registry
from modules.bodies.settings import start

_THERE = {True: "there now", False: "not there now", None: "only the program running it knows if it is there"}


def of(character: str) -> list[Body]:
    """From the settings alone: the live bodies belong to the programs that run them."""
    return start(character, Registry()).of(character)


def state(body: Body) -> str:
    return f"{'real' if body.real else 'simulated'}, {_THERE[body.there()]}"
