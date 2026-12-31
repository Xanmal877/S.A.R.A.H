"""The only changes the panel can make, each through the function the command line uses."""
import asyncio
from argparse import Namespace

from modules import operator_stop
from modules.inner_world import store as inner_world_store
from modules.inner_world.config import inner_world_enabled
from modules.panel import views
from modules.soul.goals import controls as goal_controls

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


def _goal(action, ctl, character, body) -> tuple:
    try:
        return True, goal_controls.apply(character, action, body.get("id", ""), body.get("reason", ""))
    except (OSError, ValueError) as e:
        return False, str(e)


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


def _world(paused, ctl, character, body) -> tuple:
    if not inner_world_enabled():
        return False, "Her simulated home is not enabled."
    inner_world_store.set_paused(character, paused)
    return True, f"Inner world {'paused' if paused else 'resumed'}."


def _bind(function, *first):
    return lambda *rest: function(*first, *rest)


ACTIONS = {
    "proposal.approve": _bind(_proposal, _approve),
    "proposal.reject": _bind(_proposal, _reject),
    "proposal.run": _bind(_proposal, _run),
    "stop": _stop,
    "resume": _resume,
    **{f"goal.{name}": _bind(_goal, name) for name in ("focus", "pause", "resume", "drop")},
    "personality.undo": _undo,
    "personality.freeze": _freeze,
    "world.pause": _bind(_world, True),
    "world.resume": _bind(_world, False),
}
