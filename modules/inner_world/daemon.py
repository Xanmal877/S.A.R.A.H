"""Her life inside the running daemon. Nothing raised here reaches the tick."""
import logging
import time

from modules import operator_stop
from modules.inner_world import store
from modules.inner_world.config import inner_world_enabled
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.mind import taste

logger = logging.getLogger("inner_world")
# A tick is about a second apart; a longer gap was a stall, which is not lived through afterwards.
MAX_STEP_SECONDS = 10.0


class LiveWorld:
    def __init__(self, character_id, home, clock=time.monotonic, on_outcome=None, wall=time.time):
        self.character_id, self.clock = character_id, clock
        state = store.load_state(character_id, home)
        self._then = on_outcome
        self.life = InnerLife(home, state, on_change=self._write, on_outcome=self._outcome, wall=wall)
        self._home_actions = frozenset(home["actions"])
        self._home_objects = frozenset(state["objects"])
        self._session = None
        self._last = None
        self.broken = self._disk_failing = False
        self._write()

    def _outcome(self, action, outcome):
        taste.happened(self.character_id, action["id"], self.life.state["tries"].get(action["id"], []))
        if self._then:
            self._then(action, outcome)

    def attach_session(self, session):
        """The isolated host supplies a serial adapter for this exact life."""
        if self.broken or self._session is not None:
            raise RuntimeError("Inner world cannot attach another session")
        if session.life is not self.life:
            raise ValueError("Session must use this inner life")
        self._session = session

    def detach_session(self):
        """Revoke the visit before returning this life to its ordinary clock path."""
        if self._session is None:
            return
        session, self._session = self._session, None
        try:
            session.stop()
        except Exception as e:  # noqa: BLE001 - teardown must not escape a guarded tick
            logger.warning("Inner world session teardown failed: %s", type(e).__name__)
        state = self.life.state
        state["decision"] = self._home_decision(state["decision"])

    def tick(self, mental_state):
        if self._session is not None and self._session.mind is not mental_state:
            raise ValueError("Session must use this tick's mental state")
        self._guard(self._tick, mental_state)

    def save(self):
        if self._session is not None and operator_stop.is_stopped():
            self.detach_session()
        self._guard(self._write)

    def _guard(self, work, *args):
        if self.broken:
            return
        try:
            work(*args)
            self._disk_failing = False
        except OSError as e:  # a full disk passes; her life goes on and is saved later
            self.detach_session()
            if not self._disk_failing:
                logger.warning("Inner world could not use the disk: %s: %s", type(e).__name__, e)
            self._disk_failing = True
        except Exception as e:  # noqa: BLE001 - the daemon's tick must survive this
            self.detach_session()
            self.broken = True
            logger.warning("Inner world disabled for this run: %s: %s", type(e).__name__, e)

    def _write(self):
        state = self.life.state
        if self._session is None and state["objects"].keys() <= self._home_objects:
            store.save_state(self.character_id, state)
            return
        # InnerLife also saves during decisions and outcomes, before the adapter
        # returns from tick. Project the save rather than disturbing live contact.
        activity = state["activity"]
        plan = [step for step in state["plan"] if step in self._home_actions]
        snapshot = dict(state, plan=plan, promised=state["promised"] and bool(plan),
                        objects={key: value for key, value in state["objects"].items()
                                 if key in self._home_objects},
                        activity=activity if activity and activity["action"] in self._home_actions else None,
                        decision=self._home_decision(state["decision"]))
        if talk := state.get("talk"):
            was, left = talk["was"], talk["left"]
            snapshot["talk"] = dict(talk, was=was if was in self._home_actions else None,
                                    left=left if left and left["action"] in self._home_actions else None)
        was_paused = state["paused"]
        try:
            store.save_state(self.character_id, snapshot)
        finally:
            # The store still merges these disk-owned values under its lock.
            state["paused"], state["asked"] = snapshot["paused"], snapshot["asked"]
            if "visit" in snapshot:
                state["visit"] = snapshot["visit"]
            if state["paused"] and not was_paused and self._session is not None:
                self._session.revoke()

    def _home_decision(self, decision):
        if not decision:
            return None
        action = decision.get("action")
        if action is not None and (not isinstance(action, str) or action not in self._home_actions):
            return None
        plans = decision.get("plans")
        if isinstance(plans, list) and any(
            isinstance(row, dict) and isinstance(row.get("steps"), list)
            and any(isinstance(step, str) and step not in self._home_actions for step in row["steps"])
            for row in plans
        ):
            return None  # The explanation can describe the discarded plan too.
        ranked = decision.get("ranked")
        if isinstance(ranked, list):
            return dict(decision, ranked=[row for row in ranked if isinstance(row, dict)
                                         and isinstance(row.get("id"), str)
                                         and row["id"] in self._home_actions])
        return decision

    def _tick(self, mental_state):
        self._read_pause()
        paused = self.life.state["paused"]
        stopped = (self._session is not None or not paused) and operator_stop.is_stopped()
        if stopped:
            self.detach_session()
        if stopped or paused:
            if self._session is not None:
                self._session.revoke()
            if self._last is not None:
                self._last = None
                self._write()
            return
        now = self.clock()
        elapsed = 0.0 if self._last is None else min(MAX_STEP_SECONDS, max(0.0, now - self._last))
        self._last = now
        if self._session is None:
            self.life.tick(elapsed, mental_state)
        else:
            self._session.tick(elapsed)

    def _read_pause(self):
        """Picks up `sarah_ctl.py world pause` and `world ask`. Read every tick: file times are too coarse to
        show that a write happened."""
        try:
            saved = store.saved(self.character_id)
        except ValueError:
            self.detach_session()
            return
        if saved is None:
            self.detach_session()
            return
        if type(saved.get("paused")) is bool:
            self.life.state["paused"] = saved["paused"]
        store.newer_request(self.life.state, saved)
        store.newer_visit(self.life.state, saved)


def start(character_id, on_outcome=None) -> LiveWorld | None:
    if not inner_world_enabled():
        return None
    try:
        return LiveWorld(character_id, load_home(), on_outcome=on_outcome)
    except Exception as e:  # noqa: BLE001 - a bad home or disk must not stop the daemon
        logger.warning("Inner world disabled: %s", e)
        return None
