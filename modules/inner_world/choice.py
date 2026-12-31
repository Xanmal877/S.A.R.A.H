"""What calls her. A pure ranking: the same inputs give the same order."""
from modules.inner_world import experience
from modules.inner_world.world import current_facts, holds, surroundings

THRESHOLD = 0.4
WALK_COST = 0.002
RECENT_PENALTY = 0.6
RECENT_SECONDS = 4 * 3600
WALK_SECONDS = 1.0


def steps_to(home, position, cell) -> int | None:
    """Cells to walk, or None. The walls never move, so each way is found once."""
    ways = home.setdefault("ways", {})
    if (position, cell) not in ways:
        path = home["world"].path_to(position, cell)
        ways[position, cell] = len(path) - 1 if path else None
    return ways[position, cell]


def learn_ways(home):
    """Done once at the start, so that no decision pays for finding paths."""
    cells = {action["cell"] for action in home["actions"].values()}
    for position in {home["start"], *cells}:
        for cell in cells:
            steps_to(home, position, cell)


def rank_actions(home, *, needs, drives, traits, position, objects, facts, last_done, now,
                 seed=0, tries=None, familiar=None, doubt=None, around=None) -> list[dict]:
    """Every action with its full breakdown; available ones first, strongest first."""
    known = current_facts(home, facts, now, doubt)
    around = around or surroundings(home, seed, objects, now)
    tries, familiar = tries or {}, familiar or {}
    rows = []
    for action in home["actions"].values():
        steps = steps_to(home, position, action["cell"])
        walk = WALK_COST * (steps or 0)
        why = experience.curious(action, tries, last_done, facts, known)
        rows.append({
            **_weigh(action, needs, drives, traits, tries.get(action["id"]), familiar.get(action["id"]), now),
            "walk": walk, "recent": _recent_penalty(last_done.get(action["id"]), now),
            "curious": why,
            "curiosity": experience.CURIOSITY * max(0.0, drives["explore"]) if why else 0.0,
            "blocked": _blocked(action, steps, objects, around, known, now),
        })
    for row in rows:
        row["pull"] = row.pop("base") + row["curiosity"] - row["walk"] - row["recent"]
    return sorted(rows, key=lambda row: (row["blocked"] is not None, -row["pull"], row["id"]))


def _weigh(action, needs, drives, traits, tries, familiar, now):
    eased = sum(amount * needs[need] for need, amount in action["eases"].items())
    drive = max(0.0, drives[action["drive"]])
    factor = personality_factor(action.get("suits", {}), traits)
    expected = experience.chance(tries)
    fresh = (eased + drive) * factor * experience.expectation_scale(expected)
    familiarity = experience.familiarity_factor(familiar, now, max(needs[n] for n in action["eases"]))
    return {"id": action["id"], "label": action["label"], "drive": action["drive"], "eased": eased,
            "drive_value": drive, "factor": factor, "expected": expected,
            "familiarity": familiarity, "dulled": fresh * (1.0 - familiarity), "base": fresh * familiarity}


def chosen(ranked) -> dict | None:
    best = ranked[0]
    return best if best["blocked"] is None and best["pull"] >= THRESHOLD else None


def personality_factor(suits, traits) -> float:
    if not suits:
        return 1.0
    mean = sum(tilt * (traits[name] - 50) / 50 for name, tilt in suits.items()) / len(suits)
    return max(0.25, min(2.0, 1.0 + mean))


def _recent_penalty(done_at, now):
    if done_at is None:
        return 0.0
    return RECENT_PENALTY * max(0.0, min(1.0, 1.0 - (now - done_at) / RECENT_SECONDS))


def _blocked(action, steps, objects, around, known, now):
    if steps is None:
        return "she cannot get there"
    if not holds(action.get("when", {}), objects, around, now):
        return "not possible as things are"
    for key, value in action.get("futile_while", {}).items():
        if known.get(key) == value:
            return f"she knows it will not work now ({key}: {value})"
    return None
