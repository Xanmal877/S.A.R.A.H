"""What doing things has taught her: familiarity, curiosity and what to expect. No chance."""
import math
import time

FAMILIAR_STEP = 0.25
FAMILIAR_FADE_SECONDS = 57600  # about 5% is left after two world days
FAMILIAR_FLOOR = 0.5
PRESSING_FROM, PRESSING_FULL = 0.6, 0.8
CURIOSITY = 0.3
TRIES_KEPT = 20
PRIOR, PRIOR_WEIGHT = 0.5, 2
SURPRISE = 0.6
DOUBT_MOST = 3


def familiarity(entry, now) -> float:
    if not entry:
        return 0.0
    return entry["level"] * math.exp(-max(0.0, now - entry["at"]) / FAMILIAR_FADE_SECONDS)


def familiarity_factor(entry, now, need) -> float:
    """How much of the pull is left. A pressing need is not dulled by habit."""
    pressing = max(0.0, min(1.0, (need - PRESSING_FROM) / (PRESSING_FULL - PRESSING_FROM)))
    return 1.0 - (1.0 - FAMILIAR_FLOOR) * familiarity(entry, now) * (1.0 - pressing)


def chance(tries) -> float:
    recent = (tries or [])[-TRIES_KEPT:]
    return (PRIOR * PRIOR_WEIGHT + sum(recent)) / (PRIOR_WEIGHT + len(recent))


def expectation_scale(expected) -> float:
    """0.7 when it never works, 1.0 when she cannot tell, 1.1 when it always does."""
    return 1.0 + (expected - PRIOR) * (0.6 if expected < PRIOR else 0.2)


def curious(action, tries, last_done, facts, known) -> str | None:
    if action["id"] not in tries and action["id"] not in last_done:
        return "it is new to her"
    learned = {key for outcome in action["outcomes"] for key in outcome.get("learns", {})}
    if any(key in facts and key not in known for key in learned):
        return "she no longer knows how it stands"
    return None


def record(state, action_id, succeeded, now) -> float:
    """Notes one finished try; returns the chance she had given it."""
    tries = state["tries"].get(action_id, [])
    expected = chance(tries)
    state["tries"][action_id] = [*tries, succeeded][-TRIES_KEPT:]
    level = min(1.0, familiarity(state["familiar"].get(action_id), now) + FAMILIAR_STEP)
    state["familiar"][action_id] = {"level": level, "at": now}
    return expected


def note_surprise(state, kinds, surprised):
    """A surprise makes her trust what she knows of those things for less long; being right mends it."""
    for key in kinds:
        level = state["doubt"].get(key, 0) + (1 if surprised else -1)
        if level > 0:
            state["doubt"][key] = min(level, DOUBT_MOST)
        else:
            state["doubt"].pop(key, None)


def feel(mental_state, action, worked):
    """An attempt always costs; only success eases. `worked` may be a chance she expects."""
    changes = dict(action.get("costs", {}))
    if worked:
        for need, amount in action["eases"].items():
            changes[need] = changes.get(need, 0.0) - amount * worked
    needs = mental_state.needs
    moved = getattr(mental_state, "moved", {})
    for need, amount in changes.items():
        setattr(needs, need, max(0.0, min(1.0, getattr(needs, need) + amount)))
        if amount:
            moved[need] = {"why": action.get("label", "something at home"), "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    mental_state.drives.calculate_all(needs, mental_state.mbti)

