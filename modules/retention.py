"""Automatic retention (#87). Owner, 2026-12-30: finished proposals and outdated
facts may go after 90 days. Active facts, goals, open or interrupted proposals,
unconfirmed hypotheses, episodes and backups are never touched here (the
daily run also joins her own moments of a finished day, modules/mind/keep.py);
`sarah_ctl.py expire` is the operator's own, wider command."""
import asyncio
import logging
import re
import time
from datetime import datetime, timedelta

from modules import audit_log, operator_stop, quiet_hours
from modules.memory.json_file_store import state_root
from modules.memory.semantic_memory import get_semantic_store
from modules.mind import keep
from modules.soul.action_proposals.action_proposals import get_action_proposal_store

logger = logging.getLogger("Retention")

KEEP_DAYS = 90
SWEEP_INTERVAL_S = 24 * 3600
# What an atomic write leaves behind when the process is killed before the rename.
_LEFTOVER = re.compile(r"(tmp|\.heartbeat-)[a-z0-9_]{8}")
LEFTOVER_AGE_S = 3600


def remove_leftovers() -> None:
    root = state_root()
    for path in (*root.glob("*"), *root.glob("state/*/*")):
        try:
            if (_LEFTOVER.fullmatch(path.name) and path.is_file() and not path.is_symlink()
                    and time.time() - path.stat().st_mtime > LEFTOVER_AGE_S):
                path.unlink()
        except FileNotFoundError:
            pass


def sweep(character_id, now=None) -> tuple[int, int]:
    """Drop what ended more than KEEP_DAYS ago; returns (proposals, fact revisions)."""
    cutoff = ((now or datetime.now()) - timedelta(days=KEEP_DAYS)).isoformat(timespec="microseconds")
    proposals = get_action_proposal_store(character_id).remove_finished(cutoff)
    facts = get_semantic_store(character_id).forget_old_revisions(
        cutoff, f"older than {KEEP_DAYS} days", by="automatic retention", orphans=False)
    if proposals or facts:
        logger.info("Retention: dropped %s finished proposal(s) and %s outdated fact revision(s) "
                    "older than %s days", proposals, facts, KEEP_DAYS)
        audit_log.note("memory.expired", "retention", f"proposals={proposals} fact_revisions={facts}", "runtime")
    return proposals, facts


class Retention:
    """Sweeps at start and then daily, off the event loop; paused by an operator stop."""

    def __init__(self, character_id, clock_fn=lambda: time.clock_gettime(time.CLOCK_BOOTTIME)):
        self.character_id = character_id
        self.clock_fn = clock_fn
        self._next = -float("inf")
        self._task = None

    def poll(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if self.clock_fn() < self._next or operator_stop.is_stopped() or quiet_hours.frees_computer():
            return
        self._next = self.clock_fn() + SWEEP_INTERVAL_S
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        await asyncio.to_thread(audit_log.note_route)
        try:
            await asyncio.to_thread(remove_leftovers)
            await asyncio.to_thread(sweep, self.character_id)
            await asyncio.to_thread(keep.consolidate, self.character_id)
        except Exception as e:  # noqa: BLE001 - housekeeping must never break the loop
            logger.warning("Retention sweep failed: %s", type(e).__name__)
