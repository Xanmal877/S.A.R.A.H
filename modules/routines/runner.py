"""The daemon's side: what is due, one run at a time, off the tick, with limits and retries."""
import asyncio
import logging
import time
from datetime import datetime

from modules import operator_stop, quiet_hours
from modules.routines import store, tasks, triggers
from modules.soul.goals import cancel, events
from modules.system import notifications

CHECK_S = 5
EVENT_S = 60
FIRST_PAUSE_S = 30
MAX_PAUSE_S = 600
BUSY_PAUSE_S = 30
logger = logging.getLogger("Routines")


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds")


def _run_row(due, started, outcome, result, seconds=0.0, tries=0, quiet=False) -> dict:
    return {"due": _iso(due), "at": _iso(started), "outcome": outcome, "result": result,
            "seconds": round(seconds, 1), "tries": tries, "quiet": quiet}


def _pending(due: float, now: float, manual=False) -> dict:
    return {"due": due, "tries": 0, "next_try": now, "running": False, "manual": manual}


def _new_subjects(row: dict, seen_now) -> bool:
    """Whether something appeared that was not there at the last look; the first look only records."""
    found = (seen_now or {}).get(row["trigger"]["event"])
    if found is None:
        return False
    before, row["seen"] = row["seen"], sorted(found)
    return before is not None and bool(set(found) - set(before))


def _plan(row: dict, now: float, seen_now) -> list:
    """Turn what has come due into `pending`; returns the runs to note as missed."""
    if row["run_now"] is not None and row["pending"] is None:
        row["pending"], row["run_now"] = _pending(row["run_now"], now, manual=True), None
    if not row["on"]:
        return []
    if row["trigger"]["kind"] == "event":
        if _new_subjects(row, seen_now) and row["pending"] is None:
            row["pending"] = _pending(now, now)
        return []
    if row["pending"] is not None:
        return []
    if row["since"] > now + triggers.MAX_EVERY_MIN * 60:  # the clock was set ahead and then back
        row["since"] = now
    due, count = triggers.due_between(row["trigger"], row["zone"], row["since"], now)
    if due is None:
        return []
    row["since"] = due
    late = now > due + row["deadline_s"]
    if not late:
        row["pending"], count = _pending(due, now), count - 1
    if not count:
        return []
    return [_run_row(due, now, "missed", f"not run: {count} time(s) passed their deadline")]


def recover(character, now: float) -> None:
    """A run that was under way when she went down is noted and not run again."""
    with store.editing(character) as data:
        for row in data["routines"]:
            pending = row["pending"]
            if pending and pending["running"]:
                store.note_run(row, _run_row(pending["due"], now, "interrupted",
                                             "the run never finished (she went down); not run again",
                                             tries=pending["tries"]))
                row["pending"] = None


def claim(character, now: float, seen_now=None) -> tuple:
    """(the routine to run now or None, [(routine, missed run)]); marked running before it starts."""
    noted, ready = [], []
    with store.editing(character) as data:
        for row in data["routines"]:
            missed = _plan(row, now, seen_now)
            pending = row["pending"]
            if pending and now > pending["due"] + row["deadline_s"]:
                outcome = "failed" if pending["tries"] else "missed"
                missed.append(_run_row(pending["due"], now, outcome, pending.get("error", "its deadline passed"),
                                       tries=pending["tries"]))
                row["pending"] = pending = None
            for run in missed:
                store.note_run(row, run)
                noted.append((row, run))
            if pending and pending["next_try"] <= now:
                ready.append(row)
        job = min(ready, key=lambda r: r["pending"]["due"], default=None)
        if job:
            job["pending"].update(running=True, tries=job["pending"]["tries"] + 1)
    return job, noted


def _after_failure(row: dict, pending: dict, now: float) -> bool:
    """Whether another try fits, with growing pauses."""
    pause = min(MAX_PAUSE_S, FIRST_PAUSE_S * 2 ** (pending["tries"] - 1))
    if pending["tries"] > row["retries"] or now + pause >= pending["due"] + row["deadline_s"]:
        return False
    pending.update(running=False, next_try=now + pause)
    return True


def finish(character, job: dict, now: float, outcome: str, done: dict, seconds: float):
    """Record how a try ended; the run to report, or None when it will be tried again or was stopped."""
    with store.editing(character) as data:
        row = next((r for r in data["routines"] if r["id"] == job["id"]), None)
        pending = row and row["pending"]
        if not pending or row["stops"] != job["stops"]:
            if row and outcome == "stopped":
                store.note_run(row, _run_row(job["pending"]["due"], now, outcome, done["result"],
                                             seconds, job["pending"]["tries"]))
            return None
        if outcome == "busy":
            pending.update(running=False, tries=pending["tries"] - 1, next_try=now + BUSY_PAUSE_S)
            return None
        if outcome == "stopped":  # by the operator stop or quiet time: it waits, up to its deadline
            pending.update(running=False, tries=pending["tries"] - 1, next_try=now)
            return None
        if outcome == "failed":
            pending["error"] = done["result"]
            if _after_failure(row, pending, now):
                return None
        run = _run_row(pending["due"], now - seconds, outcome, done["result"], seconds,
                       pending["tries"], done.get("quiet", False))
        store.note_run(row, run)
        row["pending"] = None
    return run


def tell(row: dict, run: dict, message: str = None) -> None:
    if row["notify"] and not run["quiet"]:
        notifications.send_notification(f"Routine: {row['name']}",
                                        message or f"{run['outcome']}: {run['result']}")


class _Guard(cancel.Guard):
    """The rounds' guard, with the routine's own stop as one more reason."""
    def __init__(self, character_id, job):
        super().__init__(character_id)
        self.job = job

    def reason(self):
        why = super().reason()
        if why:
            return why
        try:
            row = store.find(store.load(self.character_id), self.job["id"])
        except OSError:
            return None
        except ValueError:
            return "the routine was removed"
        return "the routine was stopped" if row["stops"] != self.job["stops"] else None


class Runner:
    def __init__(self, character_id, round_fn=None, history=None, *, clock=time.time,
                 observe=events.observe, pause=asyncio.wait_for):
        self.character_id = character_id
        self.round_fn = round_fn
        self.history = history or (lambda character: [])
        self.clock, self.observe, self.wait_for = clock, observe, pause
        self._next = self._next_events = -float("inf")
        self._task = self._guard = None

    def poll(self) -> None:
        if (self._task is not None and not self._task.done()) or self.clock() < self._next:
            return
        self._next = self.clock() + CHECK_S
        if store.exists(self.character_id):
            self._task = asyncio.create_task(self.step())

    async def step(self) -> None:
        try:
            await self._step()
        except Exception as e:  # noqa: BLE001 - a routine must never break the loop
            self._next = self.clock() + EVENT_S
            logger.warning("Routines could not be run: %s", type(e).__name__)

    async def _events(self):
        if self.clock() < self._next_events or not any(
                r["on"] and r["trigger"]["kind"] == "event"
                for r in store.load(self.character_id)["routines"]):
            return None
        self._next_events = self.clock() + EVENT_S
        return await asyncio.to_thread(self.observe, self.character_id)

    async def _step(self) -> None:
        # No run is under way here, so one still marked as running never finished.
        await asyncio.to_thread(recover, self.character_id, self.clock())
        if operator_stop.is_stopped() or quiet_hours.quiet() or (self._guard and self._guard.running):
            return
        job, noted = await asyncio.to_thread(claim, self.character_id, self.clock(), await self._events())
        for row, run in noted:
            await asyncio.to_thread(tell, row, run)
        if job:
            await self._run(job)

    async def _work(self, job, budget) -> dict:
        task = job["task"]
        if task["kind"] == "tool":
            return await tasks.run_tool(self.character_id, task, self._guard, budget)
        if task["kind"] == "goal":
            if self.round_fn is None:
                raise tasks.Failed("rounds are not available")
            return await self.round_fn(task["goal"])
        return await asyncio.to_thread(tasks.report, self.character_id, task["kind"],
                                       datetime.fromtimestamp(self.clock()), self.history)

    async def _attempt(self, job) -> tuple:
        """(outcome, what came of it), ended by the run limit or the deadline, whichever is first."""
        left = job["pending"]["due"] + job["deadline_s"] - self.clock()
        budget = max(0.01, min(job["max_runtime_s"], left))
        self._guard = guard = _Guard(self.character_id, job)
        try:
            return "ok", await guard.model(lambda: self.wait_for(self._work(job, budget), budget))
        except cancel.RoundCancelled as e:
            return "stopped", {"result": str(e)}
        except tasks.Busy:
            return "busy", {}
        except TimeoutError:
            return "failed", {"result": f"ended after {budget:g} s, its limit"}
        except tasks.Failed as e:
            return "failed", {"result": str(e)}
        except Exception as e:  # noqa: BLE001
            return "failed", {"result": type(e).__name__}

    async def _run(self, job) -> None:
        started = self.clock()
        outcome, done = await self._attempt(job)
        run = await asyncio.to_thread(finish, self.character_id, job, self.clock(), outcome, done,
                                      self.clock() - started)
        if run:
            await asyncio.to_thread(tell, job, run, done.get("message") if outcome == "ok" else None)
