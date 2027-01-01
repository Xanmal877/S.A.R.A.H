"""He walks in on her: what she was doing waits, and the talk becomes one row of her day."""
from modules.inner_world import diary
from modules.inner_world.choice import THRESHOLD
from modules.inner_world.store import HISTORY_LIMIT, clean_visit

STAYS = 300.0  # real seconds after his last word that she is still with him
AHEAD = 60.0  # a clock set back a little is not a note from the future


def here(at, now) -> bool:
    return -AHEAD <= now - at < STAYS


def unseen(state, now):
    """His note, when it is new and he is still here."""
    note = clean_visit(state.get("visit"))
    return note if note and note["seq"] > state.get("visited", 0) and here(note["at"], now) else None


def attend(life, mental_state):
    state, now = life.state, life.wall()
    seq = (clean_visit(state.get("visit")) or {}).get("seq", 0)
    note, talk = unseen(state, now), state.get("talk")
    stays = note and talk and note["at"] - talk["last"] < STAYS
    changed = seq > state.get("visited", 0)
    if changed:
        state["visited"] = seq
    if talk and not stays and (note or not here(talk["last"], now)):
        _part(life, state.pop("talk"), mental_state)
        changed = True
    if stays:
        talk["last"] = max(talk["last"], note["at"])
    elif note:
        activity, state["activity"] = state["activity"], None
        state["talk"] = {"since": note["at"], "last": note["at"],
                         "was": activity and activity["action"], "left": activity}
    if changed:
        life.on_change()


def _part(life, talk, mental_state):
    """One row for the whole talk, then what she left is weighed like any other action."""
    state, now = life.state, life.state["world_seconds"]
    noticed = diary.talked(life.home, state, talk["was"], talk["last"] - talk["since"])
    state["history"] = [*state["history"], {
        "at": now, "action": "talk", "label": "a talk with him", "succeeded": True, "noticed": noticed,
        "story": "", "expected": 1.0, "surprise": 0.0, "learned": {}, "reason": "He came by.",
        "numbers": {}}][-HISTORY_LIMIT:]
    left = talk["left"]
    if not left or state["activity"]:
        return
    row = next((row for row in life.rank(mental_state) if row["id"] == left["action"]), None)
    if row and row["blocked"] is None and row["pull"] >= THRESHOLD:
        state["activity"] = left
    else:
        state["plan"], state["promised"], state["next_decision"] = [], False, now
