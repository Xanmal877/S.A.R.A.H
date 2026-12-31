"""
Autonomous reflection scheduler: coordinates perception capture (screen watching)
and reflection (reasoning) on separate intervals, with background task management
and duplicate suppression.

Key behaviors:
- Perception: first immediately, then on 1s interval
- Reflection: first immediately, then on 60s interval (default)
- At most one reflection task in flight; new checks do not cancel active tasks
- Exact-text suggestion cache with bounded size
- Optional monotonic clock injection for testing
- Safe shutdown handling
"""

import asyncio
import logging
import time
from datetime import date
from typing import Awaitable, Callable, Optional

from modules import operator_stop

logger = logging.getLogger("ReflectionScheduler")
SHUTDOWN_GRACE_S = 5.0
PERCEPTION_TICK_WAIT_S = 0.1
AUTONOMOUS_OVERDUE_S = 180.0
# After this many failed reflections in a row the wait doubles each time, up to
# BACKOFF_CAP_S, so a signed-out or rate-limited model is not asked every minute.
BACKOFF_AFTER = 10
BACKOFF_CAP_S = 3600.0
HELD_DAYS = 7


def _clock_with_suspend() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class ReflectionScheduler:
    """Coordinates perception and reflection intervals with injectible clock and
    background task management.
    
    Perception (screen watching):
    - First immediately
    - Then at 1s intervals
    
    Reflection (reasoning loop):
    - First immediately
    - Then at configured interval (default 60s)
    - At most one task in flight (new calls do not cancel active tasks)
    - Optional timeout for wrapped operations
    
    Suggestion cache:
    - Bounded exact-text deduplication
    - Evicts oldest on overflow
    """
    
    def __init__(
        self,
        perception_fn: Callable[[], Awaitable[Optional[bool]]],
        reflection_fn: Callable[[], Awaitable[Optional[bool]]],
        perception_interval_s: float = 1.0,
        reflection_interval_s: float = 60.0,
        suggestion_cache_size: int = 50,
        clock_fn: Optional[Callable[[], float]] = None,
        quiet_fn: Optional[Callable[[], Optional[str]]] = None,
    ):
        """
        Args:
            perception_fn: async callable for screen capture/perception
            reflection_fn: async callable for reasoning/reflection
            perception_interval_s: interval between perception calls (default 1s)
            reflection_interval_s: interval between reflection calls (default 60s)
            suggestion_cache_size: max size of exact-text suggestion dedup (default 50)
            clock_fn: optional time function (defaults to CLOCK_BOOTTIME, which keeps counting in suspend)
            quiet_fn: why the operator wants quiet now, or None; while quiet nothing new starts (#97)
        """
        self.perception_fn = perception_fn
        self.reflection_fn = reflection_fn
        self.perception_interval_s = perception_interval_s
        self.reflection_interval_s = reflection_interval_s
        self.suggestion_cache_size = suggestion_cache_size
        self.clock_fn = clock_fn or _clock_with_suspend
        self.quiet_fn = quiet_fn
        self._held_last_s = -float('inf')
        self._held_back = {}
        
        # Timing state
        self._perception_last_s = -float('inf')
        self._reflection_last_s = -float('inf')
        self._reflection_failures = 0
        
        self._perception_task: Optional[asyncio.Task] = None
        self._reflection_task: Optional[asyncio.Task] = None
        
        # Suggestion cache: set of recently seen text suggestions
        self._suggestion_cache: list = []  # ordered, for FIFO eviction
        
        # Shutdown flag
        self._shutdown = False
        
        # Diagnostics counters
        self._perception_calls = 0
        self._reflection_calls = 0
        self._reflection_skipped_in_flight = 0
        self._cache_evictions = 0
        self._perception_status = 'disabled' if perception_interval_s == float('inf') else 'unknown'
        self._reflection_status = 'disabled' if reflection_interval_s == float('inf') else 'unknown'
    
    # ===== Clock
    
    def _now(self) -> float:
        """Current monotonic time."""
        return self.clock_fn()
    
    # ===== Interval gating
    
    def _quiet(self) -> bool:
        return self.quiet_fn is not None and self.quiet_fn() is not None

    def _hold_back(self, now: float) -> None:
        """Counts, per day, the rounds that were due and not started because of quiet time."""
        if now - max(self._reflection_last_s, self._held_last_s) < self.reflection_wait_s():
            return
        self._held_last_s = now
        day = date.today().isoformat()
        self._held_back[day] = self._held_back.get(day, 0) + 1
        for old in sorted(self._held_back)[:-HELD_DAYS]:
            del self._held_back[old]

    def _record_cancellations(self) -> None:
        # A task cancelled before entry never reaches the coroutine's exception handler.
        if self._perception_task is not None and self._perception_task.cancelled():
            self._perception_status = self._cancel_status()
        if self._reflection_task is not None and self._reflection_task.cancelled():
            self._reflection_status = self._cancel_status()

    def _cancel_status(self) -> str:
        return 'stopped' if operator_stop.is_stopped() else 'failed'

    async def _halt_if_stopped(self) -> bool:
        if not operator_stop.is_stopped():
            return False
        tasks = [task for task in (self._perception_task, self._reflection_task) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._record_cancellations()
        self._perception_task = self._reflection_task = None
        return True

    def _perceiving(self) -> bool:
        return self._perception_task is not None and not self._perception_task.done()

    def should_perceive(self) -> bool:
        """Check if it's time to perceive (interval gate)."""
        if self._shutdown or self._perceiving() or self.perception_interval_s == float('inf'):
            return False
        if operator_stop.is_stopped() or self._quiet():
            return False
        now = self._now()
        return (now - self._perception_last_s) >= self.perception_interval_s
    
    def should_reflect(self) -> bool:
        """Check if it's time to reflect and no task is in flight."""
        if self._shutdown or self.reflection_interval_s == float('inf'):
            return False
        if operator_stop.is_stopped():
            return False
        if self._reflection_task is not None and not self._reflection_task.done():
            self._reflection_skipped_in_flight += 1
            return False
        now = self._now()
        if self._quiet():
            self._hold_back(now)
            return False
        if self._perceiving() and now - self._perception_last_s < AUTONOMOUS_OVERDUE_S:
            return False
        return (now - self._reflection_last_s) >= self.reflection_wait_s()

    def reflection_wait_s(self) -> float:
        """The reflection interval, stretched after a run of failures."""
        extra = self._reflection_failures - BACKOFF_AFTER + 1
        if extra <= 0:
            return self.reflection_interval_s
        return max(self.reflection_interval_s, min(BACKOFF_CAP_S, self.reflection_interval_s * 2 ** min(extra, 32)))
    
    # ===== Suggestion cache
    
    def is_duplicate_suggestion(self, text: str) -> bool:
        """Check if this exact text is in the cache."""
        return text in self._suggestion_cache
    
    def record_suggestion(self, text: str) -> None:
        """Add text to cache, evicting oldest if full."""
        if text in self._suggestion_cache:
            return
        self._suggestion_cache.append(text)
        if len(self._suggestion_cache) > self.suggestion_cache_size:
            self._suggestion_cache.pop(0)
            self._cache_evictions += 1
    
    def clear_cache(self) -> None:
        """Clear the suggestion cache."""
        self._suggestion_cache.clear()
    
    # ===== Perception
    
    async def maybe_perceive(self) -> bool:
        """Invoke perception if interval gate permits. Returns True if called.
        Safe to call every tick; returns False if gated."""
        if await self._halt_if_stopped():
            return False
        if self._perception_task is not None:
            # Give reasoning a turn with the completed frame before starting another.
            if self._perception_task.done():
                self._record_cancellations()
                self._perception_task = None
            return False
        if not self.should_perceive():
            return False
        self._perception_last_s = self._now()
        self._perception_calls += 1
        task = self._perception_task = asyncio.create_task(self._run_perception())
        await asyncio.wait([task], timeout=PERCEPTION_TICK_WAIT_S)
        if task.done():
            self._record_cancellations()
            self._perception_task = None
        return True

    async def _run_perception(self) -> None:
        try:
            result = await self.perception_fn()
            if isinstance(result, str):
                self._perception_status = result
            elif result is not None:
                self._perception_status = 'ok' if result else 'failed'
        except asyncio.CancelledError:
            self._perception_status = self._cancel_status()
            raise
        except Exception:
            self._perception_status = 'failed'
            logger.exception('Perception error')
    
    # ===== Reflection
    
    def run_now(self, fn) -> Optional[asyncio.Task]:
        """Take the one reflection slot for `fn` (a routine's round); None while it is taken or held."""
        if (self._shutdown or operator_stop.is_stopped() or self._quiet()
                or (self._reflection_task is not None and not self._reflection_task.done())):
            return None
        self._record_cancellations()
        self._reflection_last_s = self._now()
        self._reflection_task = asyncio.create_task(fn())
        return self._reflection_task

    async def maybe_reflect(self) -> bool:
        """Invoke reflection if interval gate and no task in flight. Returns True if called.
        Safe to call every tick; returns False if gated or task is in flight."""
        if await self._halt_if_stopped() or not self.should_reflect():
            return False
        
        self._record_cancellations()
        self._reflection_last_s = self._now()
        self._reflection_calls += 1
        
        # Launch in background; do not await. The wrapper consumes exceptions
        # so a scheduler-owned callback can never leave an unhandled Task
        # exception behind if a caller forgets to catch one itself.
        self._reflection_task = asyncio.create_task(self._run_reflection())
        return True

    async def _run_reflection(self) -> None:
        try:
            result = await self.reflection_fn()
            if result is not None:
                self._reflection_status = 'ok' if result else 'failed'
                self._count_reflection(bool(result))
        except asyncio.CancelledError:
            self._reflection_status = self._cancel_status()
            raise
        except Exception:
            self._reflection_status = 'failed'
            self._count_reflection(False)
            logger.exception("Reflection error")

    def _count_reflection(self, ok: bool) -> None:
        self._reflection_failures = 0 if ok else self._reflection_failures + 1
        if self._reflection_failures == BACKOFF_AFTER:
            logger.warning("%s reflections failed in a row; waiting longer between tries", BACKOFF_AFTER)
    
    # ===== Diagnostics
    
    def get_diagnostics(self) -> dict:
        """Return scheduler diagnostics."""
        self._record_cancellations()
        now = self._now()
        perceiving = self._perceiving()
        reflecting = self._reflection_task is not None and not self._reflection_task.done()
        stalled = reflecting and now - self._reflection_last_s >= AUTONOMOUS_OVERDUE_S
        overdue = perceiving and now - self._perception_last_s >= AUTONOMOUS_OVERDUE_S
        perception = 'failed' if overdue else self._perception_status
        reflection = 'failed' if stalled else self._reflection_status
        if operator_stop.is_stopped():
            perception, reflection = (status if status == 'disabled' else 'stopped'
                                      for status in (perception, reflection))
        elif self._quiet():
            # A running round or capture finishes and keeps its own status.
            perception, reflection = (status if busy or status == 'disabled' else 'quiet'
                                      for status, busy in ((perception, perceiving), (reflection, reflecting)))
        return {
            "quiet_held_back": dict(self._held_back),
            "perception_task_in_flight": perceiving,
            "perception_status": perception,
            "reflection_status": reflection,
            "perception_calls": self._perception_calls,
            "reflection_calls": self._reflection_calls,
            "reflection_skipped_in_flight": self._reflection_skipped_in_flight,
            "cache_evictions": self._cache_evictions,
            "cache_size": len(self._suggestion_cache),
            "perception_seconds_since_last": now - self._perception_last_s,
            "reflection_seconds_since_last": now - self._reflection_last_s,
            "reflection_task_in_flight": reflecting,
        }
    
    # ===== Shutdown
    
    async def shutdown(self) -> None:
        """Give reasoning a grace period, then cancel it before the final save."""
        self._shutdown = True
        tasks = [task for task in (self._perception_task, self._reflection_task)
                 if task is not None and not task.done()]
        if not tasks:
            return
        if self._perception_task in tasks:
            self._perception_task.cancel()
        try:
            _, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_GRACE_S)
            if pending:
                logger.warning('Cancelling remaining callbacks after %gs shutdown grace', SHUTDOWN_GRACE_S)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
