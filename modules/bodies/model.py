from dataclasses import dataclass, field
from typing import Callable

SCREEN, HOME, ROBOT, VOICE, CHAT = "screen avatar", "simulated home", "robot", "voice", "chat"

CAN = {
    SCREEN: "move on screen, play an animation, show a speech bubble",
    HOME: "walk and do things in a simulated home",
    ROBOT: "drive, turn, dock and charge",
    VOICE: "hear and speak",
    CHAT: "read and write text",
}


class BodyTaken(ValueError):
    pass


@dataclass(frozen=True)
class Body:
    """`at` is the port or device behind the body. It only settles claims: it is not the
    identity and is never shown."""
    character: str
    kind: str
    real: bool = True
    there: Callable[[], bool | None] = lambda: None  # None: only the program that runs it knows
    detail: Callable[[], str | None] = lambda: None
    holder: object = field(default=None, repr=False)
    at: tuple | None = field(default=None, repr=False)

    @property
    def body_id(self) -> str:
        return f"{self.character}-{self.kind.replace(' ', '-')}"

    @property
    def can(self) -> str:
        return CAN[self.kind]

    def same_thing(self, other: "Body") -> bool:
        return ((self.holder is not None and self.holder is other.holder)
                or (self.at is not None and self.at == other.at))


class Registry:
    def __init__(self):
        self._bodies: dict[str, Body] = {}

    def claim(self, body: Body) -> None:
        for other in self._bodies.values():
            if other.character != body.character and other.same_thing(body):
                raise BodyTaken(f"{body.character.capitalize()} cannot take that {body.kind}: "
                                f"it is {other.character.capitalize()}'s body.")
        self._bodies[body.body_id] = body

    def release(self, holder) -> None:
        self._bodies = {key: body for key, body in self._bodies.items() if body.holder is not holder}

    def of(self, character: str) -> list[Body]:
        return [body for body in self._bodies.values() if body.character == character]

    def line(self, character: str) -> str | None:
        """The bodies she is in now, for the context: their names, then what a robot reports."""
        here = sorted(self.of(character), key=lambda body: body.kind != ROBOT)
        parts = [text.split("\n", 1) for text in (body.detail() for body in here) if text]
        if not parts:
            return None
        return "\n".join([", ".join(part[0] for part in parts), *(part[1] for part in parts if len(part) > 1)])

    def clear(self) -> None:
        self._bodies.clear()


registry = Registry()
