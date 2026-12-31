"""Her life inside the running daemon. Nothing raised here reaches the tick."""
import logging
import time

from modules import operator_stop
from modules.inner_world import store
from modules.inner_world.config import inner_world_enabled
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife

logger = logging.getLogger("inner_world")
# A tick is about a second apart; a longer gap was a stall, which is not lived through afterwards.
MAX_STEP_SECONDS = 10.0


class LiveWorld:
    def __init__(self, character_id, home, clock=time.monotonic, on_outcome=None):
        self.character_id, self.clock = character_id, clock
        state = store.load_state(character_id, home)
        self.life = InnerLife(home, state, on_change=self._write, on_outcome=on_outcome)
        self._last = None
        self.broken = self._disk_failing = False
        self._write()

    def tick(self, mental_state):
        self._guard(self._tick, mental_state)

    def save(self):
        self._guard(self._write)

    def _guard(self, work, *args):
        if self.broken:
            return
        try:
            work(*args)
            self._disk_failing = False
        except OSError as e:  # a full disk passes; her life goes on and is saved later
            if not self._disk_failing:
                logger.warning("Inner world could not use the disk: %s: %s", type(e).__name__, e)
            self._disk_failing = True
        except Exception as e:  # noqa: BLE001 - the daemon's tick must survive this
            self.broken = True
            logger.warning("Inner world disabled for this run: %s: %s", type(e).__name__, e)

    def _write(self):
        store.save_state(self.character_id, self.life.state)

    def _tick(self, mental_state):
        self._read_pause()
        if self.life.state["paused"] or operator_stop.is_stopped():
            if self._last is not None:
                self._last = None
                self._write()
            return
        now = self.clock()
        elapsed = 0.0 if self._last is None else min(MAX_STEP_SECONDS, max(0.0, now - self._last))
        self._last = now
        self.life.tick(elapsed, mental_state)

    def _read_pause(self):
        """Picks up `sarah_ctl.py world pause` and `world ask`. Read every tick: file times are too coarse to
        show that a write happened."""
        try:
            saved = store.saved(self.character_id)
        except ValueError:
            return
        if saved and type(saved.get("paused")) is bool:
            self.life.state["paused"] = saved["paused"]
        if saved:
            store.newer_request(self.life.state, saved)


def start(character_id, on_outcome=None) -> LiveWorld | None:
    if not inner_world_enabled():
        return None
    try:
        return LiveWorld(character_id, load_home(), on_outcome=on_outcome)
    except Exception as e:  # noqa: BLE001 - a bad home or disk must not stop the daemon
        logger.warning("Inner world disabled: %s", e)
        return None
