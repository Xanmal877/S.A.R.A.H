"""Her life in the simulated home: choose, walk, do, find out."""
import time

from modules.inner_world import asking, company, diary, experience, plan, stories
from modules.inner_world.store import clean_asked
from modules.inner_world.choice import THRESHOLD, WALK_SECONDS, chosen, learn_ways, rank_actions
from modules.inner_world.world import apply_changes, fill, holds, mood_of, renew, surroundings

DECIDE_EVERY = 60.0
HISTORY_LIMIT = 200
_DONE = 1e-9


class InnerLife:
    """Advances one stored state. Its only effects are on that state and on her needs."""

    def __init__(self, home, state, on_change=None, on_outcome=None, wall=time.time):
        self.home, self.state, self.wall = home, state, wall
        learn_ways(home)
        self.on_change = on_change or (lambda: None)
        self.on_outcome = on_outcome or (lambda action, outcome: None)

    def tick(self, delta: float, mental_state):
        if self.state["paused"]:
            return
        remaining = float(delta)
        if self.state.get("visit") or self.state.get("talk"):
            company.attend(self, mental_state)
        if pending(self.state):
            self._take_request(mental_state)
        while remaining > _DONE:
            activity = self.state["activity"]
            if activity is None and self.state.get("talk"):  # with him she starts nothing new
                remaining -= self._advance(remaining)
            elif activity is None:
                remaining -= self._idle(remaining, mental_state)
            elif activity["phase"] == "walking":
                remaining -= self._walk(remaining, activity)
            else:
                remaining -= self._do(remaining, activity, mental_state)

    def _advance(self, seconds):
        self.state["world_seconds"] += seconds
        return seconds

    def _idle(self, remaining, mental_state):
        wait = self.state["next_decision"] - self.state["world_seconds"]
        if wait <= _DONE:
            self._decide(mental_state)
            return 0.0
        return self._advance(min(remaining, wait))

    def rank(self, mental_state, *, opportunity=None, offered_at=None) -> list[dict]:
        state, home = self.state, self.home
        recent = state["last_done"]
        if opportunity:
            here = dict(opportunity, cell=tuple(state["position"]))
            home = dict(home, actions={**home["actions"], here["id"]: here})
            if offered_at is not None:
                recent = {**recent, here["id"]: offered_at}
        return rank_actions(
            home, needs=mental_state.needs.to_dict(), drives=mental_state.drives.to_dict(),
            traits=mental_state.mbti.to_dict(), position=tuple(state["position"]),
            objects=state["objects"], facts=state["facts"], last_done=recent,
            now=state["world_seconds"], seed=state["seed"], tries=state["tries"],
            familiar=state["familiar"], doubt=state["doubt"])

    def _around(self):
        state = self.state
        return surroundings(self.home, state["seed"], state["objects"], state["world_seconds"])

    def _take_request(self, mental_state):
        """What he asked starts at once; whatever she was at is left."""
        state = self.state
        asked = state["asked"] = clean_asked(state["asked"], self.home)  # as it came from disk
        if asked is None:
            return
        state["answered"] = asked["seq"]
        action = self.home["actions"][asked["action"]]
        now = state["world_seconds"]
        if not asking.possible(self.home, state, action["id"]):
            reason = f"He asked her to {action['label']}, but that is not possible as things are."
            state["decision"] = {"at": now, "action": None, "reason": reason, "ranked": []}
        else:
            row = next(row for row in self.rank(mental_state) if row["id"] == action["id"])
            who = "She had it in mind to" if asked.get("own") else "He asked her to"
            reason = f"{who} {action['label']}. {asked['says']}".strip()
            state["decision"] = {"at": now, "action": action["id"], "reason": reason, "ranked": []}
            state["plan"], state["promised"] = list(asked["after"]), bool(asked["after"])
            current, talk = state["activity"], state.get("talk")
            if talk:  # what he asks for wins over what he interrupted
                current, talk["left"] = current or talk["left"], None
            if current and current["action"] == action["id"]:
                current["reason"], state["activity"] = reason, current
            else:
                self._start(row, reason)
        self.on_change()

    def _start(self, row, reason):
        there = tuple(self.state["position"]) == self.home["actions"][row["id"]]["cell"]
        self.state["activity"] = {
            "action": row["id"], "phase": "doing" if there else "walking", "walked": 0.0,
            "progress": 0.0, "started": self.state["world_seconds"], "reason": reason,
            "numbers": {key: row[key] for key in
                        ("pull", "eased", "drive_value", "factor", "walk", "recent", "curiosity",
                         "expected")}}

    def _think(self, mental_state, ranked):
        """(what she does now, the reason, what she has in mind after it, the plans)."""
        needs = mental_state.needs.to_dict()
        kept = self.state["plan"] if self.state["promised"] else []
        self.state["promised"] = False
        row = next((r for r in ranked if r["id"] in kept[:1] and r["blocked"] is None
                    and r["pull"] >= THRESHOLD), None)
        if row:
            reason = _reason(row, ranked, needs, self.home) + " It is what she kept for afterwards."
            return row, reason, kept[1:], []
        pick = chosen(ranked)
        if not pick:
            return None, _reason(None, ranked, needs, self.home), [], []
        plans = plan.think(self.home, self.state, mental_state, ranked, self._around())
        pick = next(row for row in ranked if row["id"] == plans[0]["steps"][0])
        reason = f"{_reason(pick, ranked, needs, self.home)} {plan.sentence(self.home, plans)}"
        return pick, reason, plans[0]["steps"][1:], plans

    def _decide(self, mental_state):
        renew(self.home, self.state["objects"], self.state["facts"], self._around(),
              self.state["world_seconds"])
        ranked = self.rank(mental_state)
        pick, reason, after, plans = self._think(mental_state, ranked)
        now = self.state["world_seconds"]
        self.state["plan"] = after
        self.state["decision"] = {"at": now, "action": pick and pick["id"], "reason": reason,
                                  "ranked": ranked[:4], "plans": plans,
                                  "played": sum(len(p["steps"]) for p in plans)}
        if pick is None:
            self.state["next_decision"] = now + DECIDE_EVERY
            return
        self._start(pick, reason)
        self.on_change()

    def _walk(self, remaining, activity):
        step = min(remaining, WALK_SECONDS - activity["walked"])
        activity["walked"] += step
        self._advance(step)
        if activity["walked"] >= WALK_SECONDS - _DONE:
            goal = self.home["actions"][activity["action"]]["cell"]
            here = self.home["world"].next_step_toward(tuple(self.state["position"]), goal)
            self.state["position"], activity["walked"] = list(here), 0.0
            if here == goal:
                activity["phase"] = "doing"
                self.on_change()
        return step

    def _do(self, remaining, activity, mental_state):
        seconds = self.home["actions"][activity["action"]]["seconds"]
        step = max(0.0, min(remaining, seconds - activity["progress"]))
        activity["progress"] += step
        self._advance(step)
        if activity["progress"] >= seconds - _DONE:
            self._finish(activity, mental_state)
        return step

    def authored(self, outcome) -> str:
        """The outcome in the home's own words, before her diary words it."""
        return fill(outcome["notices"], self.state["objects"], self._around())

    def _noticed(self, action_id, outcome, expected, story):
        state, around = self.state, self._around()
        surprised = abs(outcome["succeeded"] - expected) > experience.SURPRISE
        aside = f" That surprised her: she had given it {expected:.0%}." if surprised else ""
        known = diary.facts(self.home, state, action_id, outcome["succeeded"], expected, around)
        room = 0 if story else self.home["diary"]["limit"] - len(aside)
        text = diary.line(self.home, state, action_id, outcome["notices"], known,
                          lambda words: fill(words, state["objects"], around), room)
        return f"{text}{aside} {story}" if story else text + aside

    def _finish(self, activity, mental_state):
        """The outcome is judged against the world as it is now, not as she expected it."""
        state, now = self.state, self.state["world_seconds"]
        action = self.home["actions"][activity["action"]]
        around = {**self._around(), "mood": mood_of(self.home, mental_state.needs.to_dict())}
        outcome = next(o for o in action["outcomes"] if holds(o["if"], state["objects"], around, now))
        apply_changes(state["objects"], outcome.get("changes", {}), now, around)
        experience.feel(mental_state, action, outcome["succeeded"])
        learned = outcome.get("learns", {})
        for key, value in learned.items():
            state["facts"][key] = {"value": value, "at": now}
        expected = experience.record(state, action["id"], outcome["succeeded"], now)
        surprise = abs(outcome["succeeded"] - expected)
        if plan.unexpected(action, outcome, expected):
            state["plan"] = []  # what she had in mind after it no longer stands
        experience.note_surprise(state, {*learned, *action.get("futile_while", {})},
                                 surprise > experience.SURPRISE)
        story = ""
        if outcome["succeeded"]:
            story = stories.advance(self.home, state, action["id"], around, now)
        noticed = self._noticed(action["id"], outcome, expected, story)
        state["history"] = [*state["history"], {
            "at": now, "action": action["id"], "label": action["label"],
            "succeeded": outcome["succeeded"],
            "noticed": noticed, "story": story,
            "expected": expected, "surprise": surprise,
            "learned": dict(learned), "reason": activity["reason"],
            "numbers": activity["numbers"]}][-HISTORY_LIMIT:]
        if outcome["succeeded"]:  # a failed try was not done; only what she learned holds her back
            state["last_done"][action["id"]] = now
        state["activity"] = None
        state["next_decision"] = now + DECIDE_EVERY
        self.on_change()
        self.on_outcome({**action, "shapes": _shaping(state, action, around["day"])}
                        if outcome["succeeded"] else action, outcome)


def pending(state) -> bool:
    return bool(state["asked"]) and state["asked"]["seq"] > state["answered"]


def _shaping(state, action, day):
    """A trait is shaped once a world day at most, so half a year of habits stays small."""
    fresh = {trait: sign for trait, sign in action.get("shapes", {}).items()
             if state["shaped"].get(trait) != day}
    state["shaped"].update(dict.fromkeys(fresh, day))
    return fresh


def _reason(pick, ranked, needs, home):
    if pick is None:
        best = ranked[0]
        return (f"Nothing calls her: the strongest pull is to {best['label']} at {best['pull']:.2f}, "
                f"and it takes {THRESHOLD:.2f}.")
    eases = ", ".join(f"{need} {needs[need]:.2f}" for need in home["actions"][pick["id"]]["eases"])
    change = _change_from(pick, ranked, home) if pick is ranked[0] else None
    notes = [note for note in (change, pick["curious"]) if note]
    aside = f" ({'; '.join(notes)})" if notes else ""
    return (f"She chose to {pick['label']}{aside}: it answers {eases}, her {pick['drive']} drive is "
            f"{pick['drive_value']:.2f}, her personality weighs it x{pick['factor']:.2f} and she gives it "
            f"{pick['expected']:.0%} to work, so it pulls {pick['pull']:.2f}.")


def _change_from(pick, ranked, home):
    """Named only when habit changed the choice: without it something else would have won."""
    usual = max((row for row in ranked if row["blocked"] is None),
                key=lambda row: row["pull"] + row["dulled"])
    if usual["id"] == pick["id"]:
        return None
    action = home["actions"][usual["id"]]
    return f"a change from {action.get('short', action['label'])}"
