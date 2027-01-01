import json
import logging
import os
import time

from modules.memory.json_file_store import locked_json, state_dir, write_json_atomic

logger = logging.getLogger("SoulPersistence")
_blocked = set()


def _state_path(character_id: str) -> str:
    return os.path.join(state_dir(character_id), "mental_state.json")


def load_mental_state(character_id: str = "sarah") -> dict:
    """Loads the last saved needs/drives/enneagram state for the given
    character, if any. Returns {} on first run (MentalState.startup()
    already treats {} as 'use defaults')."""
    path = _state_path(character_id)
    _blocked.discard(character_id)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
        error = ValueError("not a JSON object")
    except (OSError, ValueError) as e:
        error = e
    _set_aside(path, character_id, error)
    return {}


def refresh_mental_state(mental_state, character_id: str = "sarah") -> bool:
    """Takes the saved mind into this one when the file changed since it was last read here.
    Who she is stays as her soul and growth set it: an old save would make her somebody else.
    Only reads: an unreadable file is left for whoever saves to set aside."""
    try:
        with open(_state_path(character_id), encoding="utf-8") as stream:
            text = stream.read()
        if text == getattr(mental_state, "read_text", None):
            return False
        data = json.loads(text)
    except (OSError, ValueError, RecursionError):
        return False
    if not isinstance(data, dict):
        return False
    mental_state.from_dict({key: value for key, value in data.items() if key not in ("mbti", "enneagram")})
    mental_state.read_text = text
    return True


def _set_aside(path, character_id, error):
    """Keep an unreadable save for the operator instead of overwriting it with defaults."""
    aside = f"{path}.unreadable-{time.strftime('%Y%m%dT%H%M%S')}"
    try:
        os.rename(path, aside)
        logger.warning("Saved mental state was unreadable (%s); kept it as %s and started from defaults", error, aside)
    except OSError as e:
        _blocked.add(character_id)
        logger.error("Saved mental state %s is unreadable (%s) and could not be set aside (%s); "
                     "not saving over it", path, error, e)


def _take_corrections(mental_state, path) -> dict:
    """What `mood set` left in the file since the last save is taken over, not written over.
    Returns what only the command writes, for the save to keep."""
    take = getattr(mental_state, "take_corrections", None)
    if take is None:
        return {}
    try:
        with open(path, encoding="utf-8") as stream:
            saved = json.load(stream)
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    take(saved)
    return {"revisions": saved["revisions"]} if "revisions" in saved else {}


def save_mental_state(mental_state, character_id: str = "sarah") -> None:
    """Persists MentalState.to_dict() so mood/needs survive process restarts
    instead of resetting to defaults every time the daemon restarts."""
    if character_id in _blocked:
        return
    path = _state_path(character_id)
    try:
        with locked_json(path):
            kept = _take_corrections(mental_state, path)
            write_json_atomic(path, {**mental_state.to_dict(), **kept})
    except OSError as e:
        logger.warning(f"Could not save mental state to {path}: {e}")
