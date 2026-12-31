"""Small stories that continue. Each moves on when she does its action and the world allows it."""
from modules.inner_world.world import holds

KEPT_LIMIT = 30


def advance(home, state, action_id, around, now) -> str:
    """The line one story adds to what she just did, or an empty text."""
    for story in home.get("stories", []):
        if action_id in story["on"]:
            text = _step(story, state, around, now)
            if text:
                return text
    return ""


def _step(story, state, around, now):
    progress = state["stories"].get(story["id"], {"stage": 0, "day": 0, "told": False})
    if progress["stage"] >= len(story["stages"]):
        return ""
    stage = story["stages"][progress["stage"]]
    waited = around["day"] - progress["day"] - stage["after"]
    if waited < 0:
        return ""
    if holds(stage.get("if", {}), state["objects"], around, now):
        text = stage["says"]
    elif "passes" in stage and waited >= stage["late"]:
        text = stage["passes"]
    elif "waits" in stage and not progress["told"]:
        state["stories"][story["id"]] = {**progress, "told": True}
        return stage["waits"]
    else:
        return ""
    state["stories"][story["id"]] = {"stage": progress["stage"] + 1, "day": around["day"], "told": False}
    if progress["stage"] + 1 == len(story["stages"]):
        state["kept"] = [*state["kept"], story["keeps"]][-KEPT_LIMIT:]
    return text
