"""Character-scoped robotics runtime wrapper and registry.

This is the integration seam between S.A.R.A.H. and ``modules/robotics``,
modelled on ``modules/avatar/avatar_bridge.py``: one runtime per
``character_id``, looked up through a module-level registry so tools and the
observation module can resolve "whose body am I talking to" the same way
avatar tools resolve the avatar bridge.

A ``RoboticsRuntime`` owns a ``BodyIntent`` (what a planner wants the body to
do) and either a ``SimRobotBody`` (deterministic simulation) or an
acknowledgement-gated hardware ``RoboticsController``. It exposes the current
``BodyState`` and ``tick``/``close`` lifecycle.

Robotics is **disabled by default**: a runtime only builds a body when the
node's config opts in (``~/.sarah/hive_config.json`` -> ``robotics.enabled``).
When disabled, ``start``/``tick``/``close`` are no-ops and ``state`` is
``None``, so existing behavior is unchanged on every other node.

Hardware calls are blocking (serial I/O), so the async ``start``/``tick``/
``close`` methods thread-wrap the hardware path via ``asyncio.to_thread`` to
avoid stalling the asyncio event loop. The simulation path is pure CPU and
runs inline.
"""

from __future__ import annotations

import asyncio
import logging

from modules import bodies, operator_stop

from .config import load_robotics_config
from .navigation import FakeWorld
from .sim_body import SimRobotBody
from .state import BodyIntent, BodyState

logger = logging.getLogger("robotics.runtime")

# One runtime per character, keyed by character_id (mirrors AvatarBridge's
# _bridges registry). A character with no runtime is normal, not an error.
_runtimes: dict[str, RoboticsRuntime] = {}


def register_runtime(character_id: str, runtime: RoboticsRuntime) -> bool:
    """False when that body is another character's."""
    try:
        if runtime.character_id != character_id:
            raise bodies.BodyTaken(f"{character_id.capitalize()} cannot take that robot: "
                                   f"it is {runtime.character_id.capitalize()}'s body.")
        if runtime.enabled:
            bodies.registry.claim(_body(character_id, runtime))
    except bodies.BodyTaken as refused:
        logger.warning("%s", refused)
        return False
    _runtimes[character_id] = runtime
    return True


def _body(character_id: str, runtime: RoboticsRuntime) -> bodies.Body:
    hardware = runtime.mode == "hardware"
    return bodies.Body(
        character_id, bodies.ROBOT, real=hardware, holder=runtime,
        there=lambda: runtime.state is not None, detail=lambda: _telemetry(runtime),
        at=("serial", runtime.config.get("port")) if hardware else None)


def _telemetry(runtime: RoboticsRuntime) -> str | None:
    state = runtime.state
    if state is None:
        return None
    return (f"{'robot' if runtime.mode == 'hardware' else 'sim robot'}\n"
            f"Position: {state.position}\n"
            f"Heading: {state.heading}\n"
            f"Battery: {state.battery:.1f}%\n"
            f"Charging: {state.is_charging}\n"
            f"Docked: {state.docked}")


def get_runtime(character_id: str) -> RoboticsRuntime | None:
    """Return the running RoboticsRuntime for this character, or None.

    Callers must treat "no runtime yet" as normal - the same way avatar tools
    treat "no bridge yet" as normal. A runtime may also exist but be disabled
    (``runtime.enabled is False``), in which case it has no body.
    """
    return _runtimes.get(character_id)


def unregister_runtime(character_id: str, runtime: RoboticsRuntime) -> None:
    """Remove ``runtime`` if it is still the registered instance."""
    if _runtimes.get(character_id) is runtime:
        _runtimes.pop(character_id, None)
    bodies.registry.release(runtime)


class RoboticsRuntime:
    """Owns a body (sim or hardware) plus the intent a planner writes to it.

    Disabled by default. When ``enabled`` is false, ``start``/``tick``/
    ``close`` are no-ops and ``state`` is ``None``.
    """

    def __init__(self, character_id: str, config: dict | None = None) -> None:
        self.character_id = character_id
        self.config = config or load_robotics_config()
        self.intent = BodyIntent()
        self._body: SimRobotBody | None = None
        self._controller = None  # RoboticsController, imported lazily
        self._closed = False
        self._halted = False

    # ---- configuration ----------------------------------------------

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("enabled"))

    @property
    def mode(self) -> str:
        return self.config.get("mode", "sim")

    # ---- state ------------------------------------------------------

    @property
    def state(self) -> BodyState | None:
        """Current body telemetry, or ``None`` when no body is running."""
        if self._body is not None:
            return self._body.state
        if self._controller is not None:
            return self._controller_state()
        return None

    def _controller_state(self) -> BodyState:
        return self._controller.body_state

    # ---- lifecycle --------------------------------------------------

    async def start(self) -> None:
        """Build the body for this runtime, if enabled and not already closed."""
        if not self.enabled or self._closed:
            return
        if self.mode == "hardware":
            await asyncio.to_thread(self._start_hardware)
        else:
            self._start_sim()
        logger.info(
            "Robotics runtime started for '%s' (mode=%s)",
            self.character_id,
            self.mode,
        )

    def _start_sim(self) -> None:
        self._body = SimRobotBody(FakeWorld(), intent=self.intent)

    def _start_hardware(self) -> None:
        from .hardware import RoboticsController, RoboticsHardware
        from .transport import SerialTransport

        transport = SerialTransport(
            port=self.config.get("port", "/dev/ttyACM0"),
            baudrate=self.config.get("baudrate", 115200),
        )
        hardware = RoboticsHardware(transport)
        self._controller = RoboticsController(hardware)

    async def tick(self, delta: float = 1.0) -> None:
        """Execute one body step from the current intent. An operator stop idles the
        body, safe-stops hardware once, and leaves it idle after resume."""
        if not self.enabled or self._closed:
            return
        if operator_stop.is_stopped():
            self.intent.desired_action, self.intent.target_position = "idle", None
            self.intent.reason = "Stopped by operator."
            if self._controller is not None and not self._halted:
                self._halted = await asyncio.to_thread(self._controller.safe_stop)
            return
        self._halted = False
        if self._controller is not None:
            await asyncio.to_thread(self._tick_hardware, delta)
        elif self._body is not None:
            self._body.tick(delta)

    def _tick_hardware(self, delta: float) -> None:
        self._controller.body_intent = self.intent
        self._controller.execute_action(delta)

    async def close(self) -> None:
        """Safe-stop and release the body. Idempotent."""
        if self._closed:
            return
        self._closed = True
        if self._controller is not None:
            await asyncio.to_thread(self._controller.close)
            self._controller = None
        self._body = None
        unregister_runtime(self.character_id, self)
        logger.info("Robotics runtime closed for '%s'", self.character_id)
