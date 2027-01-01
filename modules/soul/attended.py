"""He spoke to her, attended. Called before an answer is put together."""
import logging
import time

from modules import operator_stop
from modules.soul import persistence, personality_growth
from modules.inner_world import store
from modules.inner_world.config import inner_world_enabled

logger = logging.getLogger("SoulAttended")
HOME_CHARACTER = "sarah"


def _her_mind_now(agent, character) -> None:
    """The one living mind: what the daemon lived through since this chat last looked."""
    mind = getattr(getattr(agent, "soul", None), "mental_state", None)
    if mind is not None and persistence.refresh_mental_state(mind, character):
        agent.personality_shifts = None  # the file holds the life's copy; growth says who she is
        personality_growth.apply(agent)


def message(agent) -> None:
    character = getattr(agent, "character_id", None)
    try:
        _her_mind_now(agent, character)
    except Exception as exc:  # noqa: BLE001 - an old mind must never stop a request
        logger.warning("Could not read her current mind: %s", type(exc).__name__)
    try:
        if character == HOME_CHARACTER and inner_world_enabled() and not operator_stop.is_stopped():
            store.visit(character, time.time())
    except (OSError, ValueError) as exc:
        logger.warning("Could not tell her home he is here: %s", type(exc).__name__)
