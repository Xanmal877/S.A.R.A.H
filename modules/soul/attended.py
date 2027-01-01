"""He spoke to her, attended. Called before an answer is put together."""
import logging
import time

from modules import operator_stop
from modules.inner_world import store
from modules.inner_world.config import inner_world_enabled

logger = logging.getLogger("SoulAttended")
HOME_CHARACTER = "sarah"


def message(agent) -> None:
    character = getattr(agent, "character_id", None)
    try:
        if character == HOME_CHARACTER and inner_world_enabled() and not operator_stop.is_stopped():
            store.visit(character, time.time())
    except (OSError, ValueError) as exc:
        logger.warning("Could not tell her home he is here: %s", type(exc).__name__)
