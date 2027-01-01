"""The only changes the panel can make, each through the function the command line uses."""
import asyncio
import time
from argparse import Namespace

from modules import operator_stop, quiet_hours
from modules.inbox import store as inbox_store
from modules.inner_world import store as inner_world_store
from modules.inner_world.config import inner_world_enabled
from modules.memory import remember
from modules.memory.semantic_memory import get_semantic_store
from modules import edits
from modules.panel import sections, views
from modules.panel.words import when
from modules.routines import store as routine_store
from modules.soul.goals import controls as goal_controls
from modules.soul.goals.commitment import read_state
from modules.soul.identity_state import notes as identity_notes
from modules.soul.identity_state import opinions as opinion_rules
from modules.soul.identity_state import owner as identity_owner
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, get_identity_state, of_someone_else
from modules.soul.person_profiles import get_person_profile_store
from modules.soul.person_profiles import owner as profile_owner
from modules import workers
from modules.workers import view as worker_view

_CHANGED = "This changed or expired since you saw it. Nothing was done; look again."


def _proposal(command, ctl, character, body) -> tuple:
    proposal_id = body.get("id", "")
    entry = ctl._store(character).get(proposal_id)
    if entry is None or views.seen(entry) != body.get("seen"):
        return False, _CHANGED
    said = []
    code = command(ctl, Namespace(character=character, proposal_id=proposal_id, note=""),
                   lambda text, error=False: said.append(str(text)))
    return code == 0, "\n".join(said)


def _approve(ctl, args, say):
    return ctl.cmd_approve(args, say)


def _reject(ctl, args, say):
    return ctl.cmd_reject(args, say)


def _run(ctl, args, say):
    return asyncio.run(ctl._run(args, say))


def _stop(ctl, character, body) -> tuple:
    operator_stop.stop(body.get("reason") or "stopped from the panel")
    return True, "Stopped. No tools and no thinking of her own until you resume."


def _resume(ctl, character, body) -> tuple:
    operator_stop.resume()
    return True, "Resumed."


def _seen_revision(body):
    """The revision a button was drawn from; None for a request that names none."""
    number = body.get("revision", "")
    return int(number) if number.isascii() and number.isdigit() and len(number) < 12 else None


def _goal(action, ctl, character, body) -> tuple:
    goal_id = body.get("id", "")
    try:
        before = read_state(character)["focus"]
        said = goal_controls.apply(character, action, goal_id, body.get("reason", ""), _seen_revision(body))
    except (OSError, ValueError) as e:
        return False, str(e)
    moved = action in ("focus", "unfocus") and before != goal_id
    return True, said + (edits.replaced(before) if moved else "")


def _personality(ctl, character, action, number=None) -> tuple:
    said = []
    code = ctl.cmd_personality(Namespace(character=character, action=action, id=number, yes=False),
                               lambda text, error=False: said.append(str(text)))
    return code == 0, "\n".join(said)


def _undo(ctl, character, body) -> tuple:
    number = body.get("id", "")
    if not (number.isascii() and number.isdigit() and len(number) < 12):
        return False, "There is no change with that id."
    return _personality(ctl, character, "undo", int(number))


def _freeze(ctl, character, body) -> tuple:
    return _personality(ctl, character, "freeze")


def _unfreeze(ctl, character, body) -> tuple:
    return _personality(ctl, character, "unfreeze")


def _identity_row(state, verb, body):
    """What the button was drawn from, as it is now."""
    field, name = body.get("field", "opinion"), body.get("id", "")
    if verb in ("accept", "decline"):
        return next((row for row in state.get("waiting", []) if row["id"] == name), None)
    if field == "opinion":
        return state["opinions"].get(name)
    if field == "note":
        row = identity_notes.find(state, name)
        return None if row is None else [name, row]
    if field not in identity_owner.FIELDS or name not in state[f"{field}s"]:
        return None
    return [name, state.get("added", {}).get(f"{field}s", {}).get(name, {})]


def _opinion(verb, ctl, character, body) -> tuple:
    state, expect = get_identity_state(character).to_dict(), _seen_revision(body)
    field = body.get("field", "opinion")
    # An older revision goes on to the store, which refuses it under its lock and says both values.
    stale = expect is not None and expect != opinion_rules.revision(state, field, body.get("id", ""))
    if not (stale and verb in identity_owner.NEEDS_REASON):
        row = _identity_row(state, verb, body)
        if row is None or sections.identity_seen(row) != body.get("seen"):
            return False, _CHANGED
    said = body.get("reason", "")  # the one text box: the new wording, or why
    text, reason = (said, "corrected in the panel") if verb == "correct" else ("", said)
    if verb in ("accept", "decline"):
        reason = f"{verb}ed in the panel"
    return identity_owner.change(character, verb, body.get("id", ""), field=field,
                                 text=text, reason=reason, expect=expect)


def _profile(verb, ctl, character, body) -> tuple:
    number = body.get("id", "")
    for person, profile in get_person_profile_store(character).to_dict()["people"].items():
        row = next((w for w in profile.get("waiting", []) if w["id"] == number), None)
        if row is None or of_someone_else(person):
            continue
        if sections.profile_change_seen(profile, row) != body.get("seen"):
            break
        said = []
        code = ctl.cmd_profile_change(Namespace(character=character, change=verb, name=number, person=person),
                                      lambda text, error=False: said.append(str(text)))
        return code == 0, "\n".join(said)
    return False, _CHANGED


def _own_profile(verb, ctl, character, body) -> tuple:
    section, key, number = body.get("section"), body.get("id", ""), body.get("revision", "")
    what = {"preferences": "preference", "name": "name"}.get(section)
    if what is None or not (number.isascii() and number.isdigit() and len(number) < 12):
        return False, _CHANGED
    store, said = get_person_profile_store(character), body.get("reason", "")  # the one text box
    if verb == "remove":
        return profile_owner.unset_entry(store, OWNER_PERSON_ID, what, key, said, int(number))
    value, reason = (body.get("value", ""), "settled in the panel") if verb == "settle" else (said, "changed in the panel")
    return profile_owner.set_entry(store, OWNER_PERSON_ID, what, key, value, reason, int(number))


def _inbox_add(ctl, character, body) -> tuple:
    try:
        _, added = inbox_store.add(character, inbox_store.OPERATOR, body.get("text", ""), source="operator")
    except (OSError, ValueError) as e:
        return False, str(e)
    return True, "Added to your inbox." if added else "That is already open in your inbox."


def _inbox_done(ctl, character, body) -> tuple:
    number = body.get("id", "")
    if not (number.isascii() and number.isdigit() and len(number) < 12):
        return False, "There is no item with that id."
    try:
        inbox_store.change(character, inbox_store.OPERATOR, int(number), {"state": "done"},
                           by="operator", only_from=("open",), revision=_seen_revision(body))
    except (OSError, ValueError) as e:
        return False, str(e)
    return True, "Done."


def _focus_on(ctl, character, body) -> tuple:
    hours = body.get("hours", "")
    if hours not in map(str, sections.FOCUS_HOURS):
        return False, "Focus lasts 1, 2 or 4 hours here."
    try:
        until = quiet_hours.focus_on(int(hours))
    except (OSError, ValueError) as e:
        return False, f"Focus unchanged: {e}"
    return True, f"Focus on until {when(until.isoformat())}."


def _focus_mode(ctl, character, body) -> tuple:
    name = body.get("mode", "")
    row = quiet_hours.MODES.get(name)
    if row is None:
        return False, "There is no such focus mode."
    try:
        until = quiet_hours.focus_on(row["button_hours"], mode=name)
    except (OSError, ValueError) as e:
        return False, f"Focus unchanged: {e}"
    return True, f"{row['label'].capitalize()} on until {when(until.isoformat())}."


def _focus_off(ctl, character, body) -> tuple:
    try:
        return True, "Focus is off." if quiet_hours.focus_off() else "Focus was not on."
    except (OSError, ValueError) as e:
        return False, f"Focus unchanged: {e}"


def _world(paused, ctl, character, body) -> tuple:
    if not inner_world_enabled():
        return False, "Her simulated home is not enabled."
    inner_world_store.set_paused(character, paused)
    return True, f"Inner world {'paused' if paused else 'resumed'}."


def _saved_fact(character, body):
    """Only what she saved from his words has a button; everything else stays on the command line."""
    number = body.get("id", "")
    if not (number.isascii() and number.isdigit() and len(number) < 12):
        return None
    fact = get_semantic_store(character).get_fact(int(number))
    return fact if fact is not None and remember.saved_unasked(fact) else None


def _memory_forget(everywhere, ctl, character, body) -> tuple:
    fact = _saved_fact(character, body)
    if fact is None:
        return False, "There is no saved fact with that id."
    if everywhere and views.forget_seen(character, fact)[1] != body.get("seen"):
        return False, _CHANGED
    said = []
    code = ctl.cmd_forget_fact(
        Namespace(character=character, fact_id=fact["fact_id"], reason="forgotten from the panel",
                  whole_topic=False, everywhere=everywhere, yes=everywhere),
        lambda text, error=False: said.append(str(text)))
    return code == 0, "\n".join(said)


def _routine(verb, ctl, character, body) -> tuple:
    try:
        if verb == "run":
            row = routine_store.request_run(character, body.get("id", ""), time.time())
            return True, f"{row['name']} runs within seconds, unless she is stopped or it is quiet time."
        row = routine_store.set_on(character, body.get("id", ""), verb == "on", time.time())
    except (OSError, ValueError) as e:
        return False, str(e)
    return True, f"{row['name']} is {verb}."


def _stop_worker(ctl, character, body) -> tuple:
    try:
        return True, worker_view.line(workers.stop(body.get("id", "")))
    except (OSError, ValueError) as e:
        return False, str(e)


def _bind(function, *first):
    return lambda *rest: function(*first, *rest)


ACTIONS = {
    "proposal.approve": _bind(_proposal, _approve),
    "proposal.reject": _bind(_proposal, _reject),
    "proposal.run": _bind(_proposal, _run),
    "stop": _stop,
    "resume": _resume,
    **{f"goal.{name}": _bind(_goal, name) for name in ("focus", "unfocus", "pause", "resume", "drop", "done")},
    **{f"opinion.{verb}": _bind(_opinion, verb) for verb in ("correct", "remove", "accept", "decline")},
    **{f"profile.{verb}": _bind(_profile, verb) for verb in ("accept", "decline")},
    **{f"profile.{verb}": _bind(_own_profile, verb) for verb in ("change", "remove", "settle")},
    "personality.undo": _undo,
    "personality.freeze": _freeze,
    "personality.unfreeze": _unfreeze,
    "inbox.add": _inbox_add,
    "inbox.done": _inbox_done,
    "memory.forget": _bind(_memory_forget, False),
    "memory.forget_everywhere": _bind(_memory_forget, True),
    **{f"routine.{verb}": _bind(_routine, verb) for verb in ("on", "off", "run")},
    "worker.stop": _stop_worker,
    "focus.on": _focus_on,
    "focus.mode": _focus_mode,
    "focus.off": _focus_off,
    "world.pause": _bind(_world, True),
    "world.resume": _bind(_world, False),
}
