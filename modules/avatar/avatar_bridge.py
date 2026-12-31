import asyncio
import json
import logging

from modules import bodies
from modules.stream_listener import StreamListener

logger = logging.getLogger("AvatarBridge")

DEFAULT_PORT = 8791

# One avatar per character actually has a body to bridge to right now, but
# keyed by character_id from the start so a second (Sarah, once she has one)
# doesn't collide on the same port.
AVATAR_PORTS = {
    "tama": 8791,
    "sarah": 8792,
}

_bridges: dict = {}


def register_bridge(character_id: str, bridge: "AvatarBridge") -> bool:
    """False when that body is another character's."""
    try:
        if bridge.character_id != character_id:
            raise bodies.BodyTaken(f"{character_id.capitalize()} cannot take that screen avatar: "
                                   f"it is {bridge.character_id.capitalize()}'s body.")
        bodies.registry.claim(bodies.Body(
            character_id, bodies.SCREEN, there=lambda: bridge.connected, holder=bridge,
            detail=lambda: "avatar" if bridge.connected else None,
            at=("tcp", bridge.port) if bridge.port else None))
    except bodies.BodyTaken as refused:
        logger.warning("%s", refused)
        return False
    _bridges[character_id] = bridge
    return True


def get_bridge(character_id: str):
    """Returns the running AvatarBridge for this character, or None if none
    has been started - callers (avatar_tools.py) must treat "no bridge yet"
    as normal, not an error, same as AvatarBridge itself treats "no avatar
    connected" as normal."""
    return _bridges.get(character_id)


class AvatarBridge(StreamListener):
    """
    Localhost-only IPC to one character's Godot avatar process (see
    ../../avatar/). Newline-delimited JSON over asyncio TCP, same framing
    convention as modules/hive/protocol.py - no new dependency (websockets
    isn't in piplist.txt) for what's a same-machine loopback channel, so no
    HMAC signing either (that defends hive's actual network boundary; this
    one never leaves 127.0.0.1).

    Python is the brain, Godot is a dumb rendering client (see avatar/scripts
    /body/avatar_body.gd's header) - this class only ever sends "cmd"
    messages out and receives "event" messages back. It does not decide
    anything itself.

    The avatar process connects to us, not the other way around, since the
    Python daemon is the long-lived side (systemd service) and the avatar
    is whatever gets started/restarted independently. If no avatar is
    connected, send_* calls deliver nothing and return False - callers (tools)
    report that plainly; "no avatar" is a normal state, not an error.
    """

    def __init__(self, character_id: str = "sarah", port: int = DEFAULT_PORT, on_event=None):
        self.character_id = character_id
        self.port = port
        self.on_event = on_event  # callable(event_name: str, args: dict)
        super().__init__()
        self._writer: asyncio.StreamWriter = None

    async def start(self):
        self._stopping = False
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", self.port)
        logger.info(f"AvatarBridge listening on 127.0.0.1:{self.port} for '{self.character_id}'")

    async def stop(self):
        if _bridges.get(self.character_id) is self:
            del _bridges[self.character_id]
        bodies.registry.release(self)
        await super().stop()

    @property
    def connected(self) -> bool:
        return self._writer is not None

    async def _serve_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        # One avatar process at a time. A reconnect (e.g. avatar restarted)
        # simply replaces the old writer - the old connection, if still
        # somehow alive, just stops receiving further commands.
        logger.info(f"Avatar client connected for '{self.character_id}'")
        self._writer = writer
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                self._handle_line(line)
        except (ConnectionResetError, asyncio.IncompleteReadError) as e:
            logger.warning(f"Avatar connection dropped: {e}")
        finally:
            if self._writer is writer:
                self._writer = None
            logger.info(f"Avatar client disconnected for '{self.character_id}'")

    def _handle_line(self, line: bytes):
        try:
            msg = json.loads(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            logger.warning(f"Malformed message from avatar: {e}")
            return

        if not isinstance(msg, dict) or msg.get("type") != "event":
            return
        name = msg.get("name")
        args = msg.get("args", {})
        if not isinstance(name, str) or not isinstance(args, dict):
            logger.warning("Dropped an avatar event without a name and argument object")
            return
        logger.info(f"Avatar event: {name} {args}")
        if self.on_event:
            self.on_event(name, args)

    async def _send(self, name: str, args: dict = None) -> bool:
        """True when the command reached a connected avatar's socket."""
        if not self._writer:
            logger.debug(f"No avatar connected, dropping command '{name}'")
            return False
        payload = json.dumps({"type": "cmd", "name": name, "args": args or {}}) + "\n"
        try:
            self._writer.write(payload.encode("utf-8"))
            await self._writer.drain()
            return True
        except (ConnectionResetError, BrokenPipeError) as e:
            logger.warning(f"Failed to send '{name}' to avatar: {e}")
            self._writer = None
            return False

    async def move_to(self, x: float, y: float, running: bool = False) -> bool:
        return await self._send("move_to", {"x": x, "y": y, "running": running})

    async def play(self, animation: str) -> bool:
        return await self._send("play", {"animation": animation})

    async def say(self, text: str) -> bool:
        return await self._send("say", {"text": text})
