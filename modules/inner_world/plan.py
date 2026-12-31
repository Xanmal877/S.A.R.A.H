"""Short plans tried in a copy of what she believes. No chance, and nothing real is touched.

She believes the facts she still trusts, the clock, the weather she sees now, and the things in plain
sight that decide what can be done. Everything else she can only expect from what usually happened."""
from modules.inner_world import experience
from modules.inner_world.choice import THRESHOLD, WALK_SECONDS, rank_actions, steps_to
from modules.inner_world.world import apply_changes, confidence, current_facts, is_night, season_of

PLANS = 6
DEPTH = 3
LATER = 0.3  # each further step counts this much of the one before
CLOSE = 0.05  # scores this near count as equal, and the surer plan is taken
CANNOT_TELL = 0.5  # how sure she is of something she relies on and holds no current fact about
TIME_COST = 0.00002  # per second of walking and doing
MENTAL_PER_WORLD_SECOND = 0.1  # the daemon ages her needs at this rate


def think(home, state, mental_state, ranked, around) -> list[dict]:
    """The plans worth trying, the one to take first: the best score, or a surer one close to it.
    On a tie the one she already had in mind."""
    firsts = [row for row in ranked if _calls(row)][:PLANS]
    kept = state["plan"][:1]
    held = next((row for row in ranked if row["id"] in kept and _calls(row)), None)
    if held and held not in firsts:
        firsts[-1:] = [held]
    plans = [play(home, state, mental_state, row, around) for row in firsts]
    plans.sort(key=lambda plan: (-plan["score"], plan["steps"][:1] != kept))
    near = [plan for plan in plans if plans[0]["score"] - plan["score"] <= CLOSE]
    if near:
        surest = min(near, key=lambda plan: plan["spread"])
        plans.remove(surest)
        plans.insert(0, surest)
    return plans


def _calls(row) -> bool:
    return row["blocked"] is None and row["pull"] >= THRESHOLD


def play(home, state, mental_state, row, around) -> dict:
    """One plan from this first step on, tried only in copies."""
    belief, mind = _believed(home, state), _imagined(mental_state)
    steps, score, weight = [], 0.0, 1.0
    unsure, weights = 0.0, 0.0
    while row:
        action = home["actions"][row["id"]]
        seconds = steps_to(home, belief["position"], action["cell"]) * WALK_SECONDS + action["seconds"]
        steps.append(row["id"])
        score += weight * (row["pull"] - TIME_COST * seconds)
        unsure += weight * (1.0 - _sureness(home, belief, action))
        weights += weight
        weight *= LATER
        if len(steps) == DEPTH:
            break
        _expect(home, belief, mind, action, seconds, around)
        row = next((r for r in _rank(home, belief, mind, around) if _calls(r)), None)
    return {"steps": steps, "score": score, "spread": unsure / weights if weights else 0.0}


def _sureness(home, belief, action) -> float:
    """How often it worked for her, times how sure she is of the facts that decide it."""
    relied = {*action.get("futile_while", {}), *usual(action).get("learns", {})}
    current = current_facts(home, belief["facts"], belief["now"], belief["doubt"])
    facts = min((confidence(home, belief["facts"], key, belief["now"], belief["doubt"])
                 if key in current else CANNOT_TELL for key in relied), default=1.0)
    return experience.chance(belief["tries"].get(action["id"])) * facts


def _believed(home, state) -> dict:
    """A copy of only what she knows. Things no condition names are not in it at all."""
    seen = {key for action in home["actions"].values() for key in action.get("when", {}) if "." in key}
    objects = {}
    for key in sorted(seen):
        item, _, field = key.partition(".")
        objects.setdefault(item, {})[field] = state["objects"][item][field]
    return {"position": tuple(state["position"]), "now": state["world_seconds"], "objects": objects,
            "facts": dict(state["facts"]), "doubt": dict(state["doubt"]), "tries": dict(state["tries"]),
            "familiar": dict(state["familiar"]), "last_done": dict(state["last_done"])}


def _imagined(mental_state):
    mind = type(mental_state)()
    for part in ("needs", "drives", "mbti"):
        getattr(mind, part).from_dict(getattr(mental_state, part).to_dict())
    return mind


def _sky(home, around, now) -> dict:
    """What she sees stays as it is; the clock she can reckon forward."""
    day = int((home["clock_start"] + now) // 86400)
    later = {**around, "night": is_night(home, now), "day": day}
    if home.get("seasons"):
        later["season"] = season_of(home, day)
    return later


def _rank(home, belief, mind, around):
    return rank_actions(
        home, needs=mind.needs.to_dict(), drives=mind.drives.to_dict(), traits=mind.mbti.to_dict(),
        position=belief["position"], objects=belief["objects"], facts=belief["facts"],
        last_done=belief["last_done"], now=belief["now"], tries=belief["tries"],
        familiar=belief["familiar"], doubt=belief["doubt"], around=_sky(home, around, belief["now"]))


def unexpected(action, outcome, chance) -> bool:
    """Whether what she found differs from what a plan counted on."""
    works = chance >= experience.PRIOR
    return outcome["succeeded"] != works or (works and outcome.get("learns", {}) != usual(action).get("learns", {}))


def usual(action) -> dict:
    """What she expects of an action: its ordinary way of working out."""
    return next((o for o in reversed(action["outcomes"]) if o["succeeded"]), action["outcomes"][-1])


def _expect(home, belief, mind, action, seconds, around):
    """Moves the copy on as if the action went the way she expects."""
    belief["now"] += seconds
    belief["position"] = action["cell"]
    mind.needs.tick(seconds * MENTAL_PER_WORLD_SECOND)
    mind.drives.tick(seconds * MENTAL_PER_WORLD_SECOND, mind.needs, mind.mbti)
    chance = experience.chance(belief["tries"].get(action["id"]))
    works = chance >= experience.PRIOR
    experience.feel(mind, action, chance)
    experience.record(belief, action["id"], works, belief["now"])
    if not works:
        return
    belief["last_done"][action["id"]] = belief["now"]
    outcome = usual(action)
    changes = {key: change for key, change in outcome.get("changes", {}).items()
               if key.partition(".")[2] in belief["objects"].get(key.partition(".")[0], {})}
    apply_changes(belief["objects"], changes, belief["now"], _sky(home, around, belief["now"]))
    for key, value in outcome.get("learns", {}).items():
        belief["facts"][key] = {"value": value, "at": belief["now"]}


def sentence(home, plans) -> str:
    def told(plan):
        return ", then ".join(home["actions"][step]["label"] for step in plan["steps"])

    best = plans[0]
    if len(plans) == 1:
        return f"She thought ahead: the one plan that calls her is to {told(best)} ({best['score']:.2f})."
    other = plans[1]
    sure = ("surer" if best["spread"] < other["spread"]
            else "less sure" if best["spread"] > other["spread"] else "as sure")
    ahead = "ahead of" if best["score"] >= other["score"] else "close behind"
    return (f"She thought ahead: the plan to {told(best)} comes to {best['score']:.2f}, {ahead} the plan "
            f"to {told(other)} at {other['score']:.2f}, and she is {sure} of it.")
