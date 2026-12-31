"""One lifetime of the daemon: the real SarahAgent and `_tick_loop`, driven through `asyncio.sleep`."""
import asyncio
from collections import Counter
from datetime import datetime, timedelta
import logging
import os
import pickle
import random
import re
import shutil
import sys
import traceback
import tracemalloc
import types

import mainAgent
import modules.tools.init_tools  # noqa: F401 - registers the tools, as main.py does
from agents import baseAgent
from agents.sarah import SarahAgent
from modules import operator_stop, quiet_hours
from modules.memory.json_file_store import state_root
from modules.perception.screen_watcher import ScreenWatcher
from modules.system import notifications
from modules.tools.tool_registry import registry
from modules.watchdog import DEFAULT_HEARTBEAT_PATH, recent_core_tick

from tests.soak import checks, world
from tests.soak.clock import CLOCK, REAL_MONOTONIC
from tests.soak.owner import SCHEDULE, Owner

KILLED = 77
DAY_STEP, NIGHT_STEP = 120, 600
# (day of a 30-day month, hour, fault); a short run squeezes the days together.
FAULTS = ((2, 14.2, "kill"), (4, 10.4, "kill"), (8, 13.0, "sleep"), (11, 10.0, "clock_back"),
          (17, 10.0, "disk_full"), (17, 12.0, "disk_ok"), (20, 9.0, "damage"), (21, 9.0, "repair"),
          (24, 0.2, "model_down"), (25, 0.2, "model_up"))
# The one-day version meets every fault in one day.
ONE_DAY = ((1, 7.8, "sleep_short"), (1, 9.3, "kill"), (1, 11.0, "clock_back"), (1, 12.2, "disk_full"),
           (1, 12.6, "disk_ok"), (1, 14.0, "damage"), (1, 14.5, "repair"), (1, 16.2, "model_down"),
           (1, 17.2, "model_up"))
DAMAGEABLE = ("reflection_log.json", "goals.json", "usage.json", "personality_growth.json",
              "commitment.json", "action_proposals.json", "semantic_memory.db", "quiet_hours.json")


def new_state(days, seed) -> dict:
    start = datetime(2027, 3, 1, 6, 0).timestamp()
    return {"days": days, "seed": seed, "wall": start, "boot": CLOCK.boot, "start": start, "done": set(),
            "rng": {}, "findings": Counter(), "warnings": Counter(), "notes": Counter(), "ran": [],
            "sizes": {}, "memory": {}, "prompts": Counter(), "requests": Counter(), "ticks": 0,
            "kills": 0, "day": 1, "finished": False}


class Sim:
    def __init__(self, state, progress):
        self.state, self.progress = state, progress
        CLOCK.wall, CLOCK.boot = state["wall"], state["boot"]
        CLOCK.mono = 1000.0
        self.kill_in = None
        self.model_rng = random.Random(f"model-{state['seed']}-{state['kills']}")
        self.model = world.Model(self.model_rng, self)
        self.disk = world.Disk(state_root())
        self.owner = Owner(state["seed"], self.note)
        if "owner" in state["rng"]:
            self.owner.rng.setstate(state["rng"]["owner"])
            self.owner.said = state["rng"]["said"]

    def note(self, text):
        self.state["notes"][text[:200]] += 1

    def bad(self, text):
        self.state["findings"][f"day {self.state['day']:02d}: {text}"[:300]] += 1

    def model_request(self, kind, prompt):
        self.state["requests"][kind] += 1
        self.state["prompts"][kind] = max(self.state["prompts"][kind], len(prompt))
        if kind != "chat":
            self.must_be_awake(f"{kind} model request")

    def note_stop(self):
        """Seen on disk after his command, not asked of the program."""
        since = self.state.pop("stopped_at", None)
        if since is not None and len(self.state["ran"]) > since:
            self.bad("a tool ran while he had stopped her")
        if (state_root() / "operator_stop.json").exists():
            self.state["stopped_at"] = len(self.state["ran"]) if since is None else since

    def must_be_awake(self, what):
        if self.state.get("stopped_at") is not None or operator_stop.is_stopped():
            self.bad(f"{what} while stopped")
        elif why := quiet_hours.quiet():
            self.bad(f"{what} while quiet ({why}) at {datetime.now():%H:%M}")

    def save(self):
        self.state.update(wall=CLOCK.wall, boot=CLOCK.boot,
                          rng={"owner": self.owner.rng.getstate(), "said": self.owner.said})
        with open(self.progress, "wb") as stream:
            pickle.dump(self.state, stream)

    def install(self):
        self.model.install()
        self.disk.install()
        world.fake_tools(registry, self.state["ran"])
        registry.register = lambda *a, **k: None  # `sarah_ctl run` must not bring the real ones back
        real_replace = os.replace

        def replace(source, *args, **kwargs):
            os.utime(source, (CLOCK.wall, CLOCK.wall))  # file times follow the simulated clock
            if self.kill_in is not None:
                self.kill_in -= 1
                if self.kill_in < 0:  # dies between writing a file and putting it in place
                    self.state["kills"] += 1
                    self.disk.full = False
                    os.replace = real_replace
                    self.save()
                    os._exit(KILLED)
            return real_replace(source, *args, **kwargs)

        os.replace = replace
        self._fake_screen()
        notifications._deliver = self._delivered
        baseAgent.asyncio = types.SimpleNamespace(**{**vars(asyncio), "sleep": self.sleep})

    def _fake_screen(self):
        def capture(_watcher):
            self.state["requests"]["capture"] += 1
            self.must_be_awake("screen capture")
            return "cGl4ZWxz"

        ScreenWatcher._capture_and_encode_sync = capture
        ScreenWatcher._frame_signature = staticmethod(lambda image: (image,))
        ScreenWatcher._is_significant_frame_change = classmethod(lambda cls, *a, **k: True)
        ScreenWatcher._privacy_blocks = self._never_blocked

    @staticmethod
    async def _never_blocked(*_args):
        return False

    def _delivered(self, title, message, urgency):
        self.state["requests"]["notification"] += 1
        if urgency != "critical" and notifications._caller.get() != notifications._OPERATOR:
            self.must_be_awake("notification")
        return notifications.SENT

    async def settle(self):
        """Let what the tick started finish before time moves on."""
        others = asyncio.all_tasks() - {asyncio.current_task(), self.main}
        if others:
            _, stuck = await asyncio.wait(others, timeout=20)
            for task in stuck:
                self.bad(f"a task did not finish: {task.get_coro().__qualname__}")

    async def sleep(self, _seconds):
        await self.settle()
        self.fresh = recent_core_tick(os.getpid(), os.path.expanduser(DEFAULT_HEARTBEAT_PATH))
        now = datetime.now()
        step = NIGHT_STEP if now.hour >= 23 or now.hour < 6 else DAY_STEP
        # mental_state drifts per tick; keep it per second although ticks are coarse.
        self.agent.soul.mental_state.tick(0.1 * (step - 1))
        CLOCK.advance(step)
        self.state["ticks"] += 1
        await self.events()
        self.save()
        if self.state["finished"]:
            raise asyncio.CancelledError

    def elapsed_day(self):
        passed = datetime.now() - datetime.fromtimestamp(self.state["start"]).replace(hour=0)
        return passed.days + 1, passed.seconds / 3600

    async def events(self):
        day, hour = self.elapsed_day()
        if day > self.state["day"]:
            self.end_of_day()
            self.state["day"] = day
            if day > self.state["days"]:
                self.state["finished"] = True
                return
        weekday = datetime.now().weekday()
        for due, only, action in SCHEDULE:
            key = (day, due, action)
            if hour >= due and only in (None, weekday) and key not in self.state["done"]:
                self.state["done"].add(key)
                self.owner.dropped = self.state.setdefault("dropped", [])
                await self.owner.act(action)
                if action in ("stop", "resume"):
                    self.note_stop()
        self.faults(day, hour)

    def faults(self, day, hour):
        days = self.state["days"]
        plan = ONE_DAY if days == 1 else [(max(1, round(d * days / 30)), h, f) for d, h, f in FAULTS]
        for when, at, fault in plan:
            key = (when, at, fault)
            if (day, hour) >= (when, at) and key not in self.state["done"]:
                self.state["done"].add(key)
                getattr(self, f"fault_{fault}")()

    def fault_kill(self):
        self.kill_in = random.Random(f"kill-{self.state['seed']}-{self.state['kills']}").randrange(12)

    def fault_sleep(self):
        CLOCK.advance(9 * 3600, suspended=True)

    def fault_sleep_short(self):
        CLOCK.advance(2 * 3600, suspended=True)

    def fault_clock_back(self):
        CLOCK.wall -= 3600

    def fault_disk_full(self):
        self.disk.full = True

    def fault_disk_ok(self):
        self.disk.full = False

    def fault_model_down(self):
        self.model.down = True

    def fault_model_up(self):
        self.model.down = False

    def fault_damage(self):
        names = [p for n in DAMAGEABLE for p in state_root().rglob(n) if "backups" not in p.parts]
        if not names:
            return
        path = random.Random(f"damage-{self.state['seed']}").choice(sorted(names))
        shutil.copy2(path, f"{path}.before-damage")
        path.write_bytes(b"{damaged" * 8)
        self.state["damaged"] = str(path)
        self.note(f"damaged {path.name}")

    def fault_repair(self):
        """The owner puts the copy back."""
        if path := self.state.pop("damaged", None):
            os.replace(f"{path}.before-damage", path)

    def end_of_day(self):
        day = self.state["day"]
        if "damaged" not in self.state and not self.disk.full:
            if not self.fresh:
                self.bad("the heartbeat is not fresh")
            checks.daily(self.state, self.bad)
        if day in checks.SIZE_DAYS or day == self.state["days"]:
            self.state["sizes"][day] = checks.sizes(state_root())
        if day in (min(5, self.state["days"]), self.state["days"]):
            self.state["memory"][day] = tracemalloc.get_traced_memory()[0]

    async def run(self):
        self.main = asyncio.current_task()
        asyncio.get_running_loop().time = REAL_MONOTONIC
        self.agent = SarahAgent()
        self.agent.watchdog.exit_fn = lambda code: self.bad("the watchdog fired")
        self.agent._start_hive = self.agent._start_avatar_bridge = self._no_network
        if not self.state["done"]:
            self.owner.setup()
            self.state["done"].add("setup")
        await self.agent.Run()

    async def _no_network(self, _resources):
        return None


class Collect(logging.Handler):
    def __init__(self, counts):
        super().__init__(logging.WARNING)
        self.counts = counts

    def emit(self, record):
        text = re.sub(r"\d+|/\S+", "N", record.getMessage().split("\n")[0])
        if record.exc_info:
            last = traceback.extract_tb(record.exc_info[2])[-1:]
            text += f" [{record.exc_info[0].__name__} at {last[0].name if last else '?'}]"
        self.counts[f"{record.levelname} {record.name}: {text}"[:220]] += 1


def lifetime(state, progress):
    """Runs until the month is over or a fault kills the process."""
    sys.stdout = open(os.devnull, "w")
    root = logging.getLogger()
    root.handlers = [Collect(state["warnings"])]
    root.setLevel(logging.WARNING)
    tracemalloc.start()
    sim = Sim(state, progress)
    sim.install()
    sim.state["requests"]["lifetime"] += 1
    try:
        asyncio.run(sim.run())
    except asyncio.CancelledError:
        pass
    except BaseException as e:  # noqa: BLE001 - this is what the soak looks for
        where = traceback.extract_tb(e.__traceback__)[-1]
        sim.bad(f"an exception reached the loop: {type(e).__name__}: {e} ({where.name}:{where.lineno})")
        state["finished"] = True
    if state["finished"]:
        checks.last_backup(sim.bad)
    sim.save()
