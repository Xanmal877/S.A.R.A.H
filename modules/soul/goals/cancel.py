"""Stop a round in flight (#130): at the model call and before its next tool call. A tool that has
started runs to its end."""

import asyncio
import logging
import time

from modules import operator_stop, quiet_hours
from modules.soul.goals import wants
from modules.soul.goals.commitment import read_state
from modules.soul.goals.goals import get_goal_store

logger = logging.getLogger("Cancel")

POLL_S = 0.25
LOOK_S = 30.0  # how often a running round looks for a responsibility of his


class RoundCancelled(Exception):
    pass


class Guard:
    def __init__(self, character_id: str, decision: dict = None, observe=None):
        self.character_id = character_id
        self.decision = decision or {}
        self.goal_id = (self.decision.get("selected") or {}).get("goal_id")
        self.running, self.finished = [], []
        self.on_late = None
        self.stopped = operator_stop.is_stopped()
        self.quiet = quiet_hours.quiet() is not None
        self.observe, self.looked = observe, time.monotonic()
        saved = read_state(character_id).get("events")
        self.known = set(saved) if isinstance(saved, dict) else set()

    def _responsibility(self):
        """One of his configured responsibilities that was not there when the round started."""
        if self.observe is None or time.monotonic() - self.looked < LOOK_S:
            return None
        self.looked = time.monotonic()
        try:
            seen = self.observe(self.character_id)
        except Exception as e:  # noqa: BLE001 - looking must never break a round
            logger.warning("Could not look for a responsibility: %s", type(e).__name__)
            return None
        new = any(wants.responsibility(kind, subject) and f"{kind}|{subject}" not in self.known
                  for kind, subjects in seen.items() for subject in subjects or ())
        return "a responsibility he configured came up" if new else None

    def _goal_reason(self):
        try:
            goal = get_goal_store(self.character_id).get_goal(self.goal_id)
            focus = read_state(self.character_id)["focus"]
        except (OSError, ValueError):
            return None
        if goal is None or goal["status"] in ("completed", "abandoned"):
            return "the goal ended"
        if goal.get("paused") or goal.get("paused_at", "") >= self.decision.get("started", "~"):
            return "the goal was paused"
        before = self.decision.get("focus", "")
        if focus not in ("", self.goal_id, before) or (before == self.goal_id != focus):
            return "the focus changed"
        return None

    def reason(self):
        if not self.stopped and operator_stop.is_stopped():
            return "the operator stopped her"
        if not self.quiet and quiet_hours.quiet() is not None:
            return "quiet time started"
        if why := self._responsibility():
            return why
        if self.goal_id is None:
            return None
        return self._goal_reason()

    def check(self) -> None:
        why = self.reason()
        if why:
            raise RoundCancelled(why)

    async def model(self, call):
        """`call()` is the model request; it is cancelled as soon as there is a reason."""
        self.check()
        task = asyncio.ensure_future(call())
        try:
            while not (await asyncio.wait({task}, timeout=POLL_S))[0]:
                self.check()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        return task.result()

    async def tool(self, name: str, call):
        """Never cancel a started tool; note that it finished, even after the round is gone."""
        task = asyncio.ensure_future(call)
        self.running.append(name)
        task.add_done_callback(lambda done: self._ended(name, done))
        return await asyncio.shield(task)

    def _ended(self, name: str, task) -> None:
        if task.cancelled() or task.exception() is not None:
            return
        self.running.remove(name)
        self.finished.append(name)
        if self.on_late:
            self.on_late(name)
