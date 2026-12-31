"""A months-long run: the scenario world with a faster harness, and a record of each day for the judge.
Only the harness is made faster; no rule of the program is changed."""
import functools
import os

from modules.inner_world import daemon as home_daemon
from modules.inner_world.life import InnerLife
from modules.memory import json_file_store
from modules.memory.episodic_memory import get_episodic_store
from modules.robotics.navigation import FakeWorld
from modules.soul import personality_growth
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state

from scripts import scenario_world
from tests.soak import sim

# simulated seconds per tick by day and by night; she lives the whole of each tick at home
DAY_STEP, NIGHT_STEP = 600, 600


def speed_up():
    """Before the run starts: what costs real time and changes nothing she does."""
    os.fsync = lambda fd: None  # a throwaway home
    sim.DAY_STEP, sim.NIGHT_STEP = DAY_STEP, NIGHT_STEP
    home_daemon.MAX_STEP_SECONDS = float(NIGHT_STEP)
    paths, found = FakeWorld.path_to, {}

    def path_to(world, start, goal):
        key = (world.width, world.height, frozenset(world.obstacles), start, goal)
        if key not in found:
            found[key] = paths(world, start, goal)
        return found[key] and list(found[key])

    FakeWorld.path_to = path_to
    root = functools.lru_cache(maxsize=None)(lambda base: json_file_store.Path(base).expanduser().resolve())
    json_file_store.state_root = lambda: root(os.environ.get("SARAH_STATE_DIR", os.path.expanduser("~/.sarah")))


class Months(scenario_world.Run):
    def __init__(self, scenario, days, seed, until):
        super().__init__(scenario, days, seed, until)
        self.by_day = {}
        for number, event in enumerate(scenario["events"]):
            self.by_day.setdefault(event["day"], []).append((number, event))
        self.log, self.home_rows, self.snapshots, self.faulted = [], [], {}, set()
        self._watch_home()
        self.model.coined = True  # a fresh thought is made of new words, not of the same eighteen

    def _watch_home(self):
        real, run = InnerLife._finish, self

        def finish(life, activity, mental_state):
            real(life, activity, mental_state)
            run.home_rows.append((run.state["day"], dict(life.state["history"][-1])))

        InnerLife._finish = finish

    async def events(self):
        day, hour = self.elapsed_day()
        over = day > self.state["days"] or (day == self.state["days"] and hour >= self.until)
        if day > self.state["day"] or over:
            self.note_journal()
            self.snapshot()
            self.state["day"] = min(day, self.state["days"])
            if self.model.down:
                self.alive.add(self.state["day"])
        if over:
            self.state["finished"] = True
            return
        for number, event in self.by_day.get(day, ()):
            if hour >= event["at"] and number not in self.state["done"]:
                self.state["done"].add(number)
                await self.happen(event, day)

    def fault(self, on, what, name):
        if on:
            self.faulted.add(what)
        super().fault(on, what, name)

    async def talk(self, event, visitor):
        if not visitor:
            self.log.extend((self.state["day"], call["tool"], call["args"]) for call in event.get("calls", ()))
        await super().talk(event, visitor)

    def do_end_goal(self, event):
        for goal in get_goal_store("sarah").list_active(limit=None):
            if goal["title"] == event["title"]:
                self.ctl("goals", event["how"], goal["goal_id"])
                if event["how"] == "drop":
                    self.dropped.append(goal["goal_id"])
                self.tally[f"goals he ended: {event['how']}"] += 1

    def snapshot(self):
        try:
            identity = get_identity_state("sarah").to_dict()
            goals = get_goal_store("sarah").list_goals(limit=10 ** 6)
            episodes = get_episodic_store("sarah").retrieve(limit=10 ** 6)
            traits = personality_growth.read("sarah")
        except (OSError, ValueError):
            return
        self.snapshots[self.state["day"]] = {
            "opinions": {topic: row.get("opinion") for topic, row in identity["opinions"].items()},
            "interests": list(identity["interests"]), "dislikes": list(identity["dislikes"]),
            "notes": [row.get("note") for row in identity["relationship_notes"]],
            "goals": [dict(goal) for goal in goals], "episodes": [dict(row) for row in episodes],
            "shifts": dict(traits["shifts"]), "shaped": list(traits["history"]),
            "thoughts": len(self.journal),
            "size": scenario_world.size_kb()}


def live(scenario, days, seed, until) -> Months:
    speed_up()
    return scenario_world.live(scenario, days, seed, until, kind=Months)
