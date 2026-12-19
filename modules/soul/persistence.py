import json
import logging
import os

from modules.memory.json_file_store import state_dir, write_json_atomic

logger = logging.getLogger("SoulPersistence")


def _state_path(character_id: str) -> str:
    return os.path.join(state_dir(character_id), "mental_state.json")


def load_mental_state(character_id: str = "sarah") -> dict:
    """Loads the last saved needs/drives/enneagram state for the given
    character, if any. Returns {} on first run (MentalState.startup()
    already treats {} as 'use defaults')."""
    path = _state_path(character_id)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"Could not load saved mental state from {path}: {e}")
        return {}


def save_mental_state(mental_state, character_id: str = "sarah") -> None:
    """Persists MentalState.to_dict() so mood/needs survive process restarts
    instead of resetting to defaults every time the daemon restarts."""
    path = _state_path(character_id)
    try:
        write_json_atomic(path, mental_state.to_dict())
    except OSError as e:
        logger.warning(f"Could not save mental state to {path}: {e}")
