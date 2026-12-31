import json

from modules.memory import local_mark
from modules.memory.change_history import ChangeHistory
from modules.memory.persistent_memory import PersistentMemory
from modules.memory.json_file_store import character_store
from modules.soul.identity_state.identity_state import active_character_id

# Per-character memory / change-history, resolved via active_character_id
# (the same contextvar the identity tools and ToolOrchestrator use) so the
# memory tools always read/write the character whose loop is running rather
# than always Sarah's. Lazy instantiation keeps the default "sarah" memory
# compatible and lets tests construct fresh stores per character.
_memories = {}
_histories = {}


def _memory():
    character_id = active_character_id.get()
    return character_store(_memories, PersistentMemory, character_id)


def _history():
    character_id = active_character_id.get()
    return character_store(_histories, ChangeHistory, character_id)


def store_memory(key: str, value: str):
    """Stores a piece of information in long-term memory."""
    _memory().store(key, value)
    return f"Successfully remembered {key}."

def retrieve_memory(key: str):
    """Retrieves a piece of information from long-term memory."""
    val = _memory().retrieve(key)
    if val and local_mark.visible([_memory().marked()], lambda marks: marks.get(key)).kept:
        return local_mark.note(1, "memory", "memories")
    return val if val else "No memory found for that key."

def record_change(request: str, action: str, result: str, files_changed: list = None, backup_path: str = None):
    """Records a system change in the history log."""
    _history().record(request, action, result, files_changed, backup_path)
    return "Change recorded in history."

def get_recent_changes():
    """Retrieves the last few changes made to the system."""
    changes = _history().get_recent()
    return local_mark.with_note(json.dumps(changes, indent=2), changes.kept, "change", "changes")
