"""What the owner asks for in her home comes first. A better idea of her own is said, then kept."""
from modules.inner_world import plan
from modules.inner_world.world import holds, surroundings

CLEARLY = 0.25  # how much better a plan of her own must score to be worth saying


def find(home, name) -> str | None:
    """The id of the action she has by that id or label."""
    wanted = " ".join(name.split()).casefold()
    return next((action["id"] for action in home["actions"].values()
                 if wanted in (action["id"].casefold(), action["label"].casefold())), None)


def possible(home, state, action_id) -> bool:
    around = surroundings(home, state["seed"], state["objects"], state["world_seconds"])
    return holds(home["actions"][action_id].get("when", {}), state["objects"], around,
                 state["world_seconds"])


def weigh(home, state, mental_state, ranked, action_id) -> tuple[str, list]:
    """(what she says first, what she keeps for after). Both empty when she has nothing better."""
    around = surroundings(home, state["seed"], state["objects"], state["world_seconds"])
    plans = plan.think(home, state, mental_state, ranked, around)
    if not plans or plans[0]["steps"][0] == action_id:
        return "", []
    row = next(row for row in ranked if row["id"] == action_id)
    asked = plan.play(home, state, mental_state, row, around)
    best = plans[0]
    if best["score"] <= asked["score"] + CLEARLY:
        return "", []
    after = [step for step in best["steps"] if step != action_id]
    told = ", then ".join(home["actions"][step]["label"] for step in best["steps"])
    return (f"She would rather {told} ({best['score']:.2f} against {asked['score']:.2f}), "
            f"and keeps that for afterwards."), after
