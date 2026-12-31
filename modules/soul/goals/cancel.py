"""Stop a round in flight (#130): at the model call and before its next tool call. A tool that has
started runs to its end."""

import asyncio

from modules import operator_stop, quiet_hours
from modules.soul.goals.commitment import read_state
from modules.soul.goals.goal_selection import ACTIONABLE_STATUSES
from modules.soul.goals.goals import UNATTENDED, get_goal_store

POLL_S = 0.25


class RoundCancelled(Exception):
    pass


class Guard:
    def __init__(self, character_id: str, decision: dict = None):
        self.character_id = character_id
        self.decision = decision or {}
        self.goal_id = (self.decision.get("selected") or {}).get("goal_id")
        self.running, self.finished = [], []
        self.on_late = None
        self.stopped = operator_stop.is_stopped()
        self.quiet = quiet_hours.quiet() is not None
        self.higher = self._higher()

    def _higher(self) -> set:
        """The owner's workable goals that rank above the round's goal."""
        if self.goal_id is None:
            return set()
        try:
            goals = get_goal_store(self.character_id).list_active(person_id=UNATTENDED, limit=None)
        except (OSError, ValueError):
            return set()
        mine = next((g for g in goals if g["goal_id"] == self.goal_id), {})
        hers = mine.get("origin") == "self"
        return {g["goal_id"] for g in goals
                if g.get("origin") != "self" and not g.get("paused") and g["status"] in ACTIONABLE_STATUSES
                and not g.get("parts")
                and g["goal_id"] != self.goal_id and (hers or g.get("priority", 3) > mine.get("priority", 3))}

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
        if self.goal_id is None:
            return None
        return self._goal_reason() or (
            "a higher goal of the owner's appeared" if self._higher() - self.higher else None)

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
