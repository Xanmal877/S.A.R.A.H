import os

from modules.memory.json_file_store import edit_json, load_json, state_dir


class PersistentMemory:
    """
    Handles long-term storage of non-secret information,
    preferences, and system configuration decisions.
    """

    def __init__(self, storage_path=None, character_id: str = "sarah"):
        # Default to a per-character file (~/.sarah/state/{character_id}/
        # memory.json) so Sarah and Tama keep isolated long-term memories.
        self.storage_path = os.path.expanduser(
            storage_path or os.path.join(state_dir(character_id), "memory.json"))
        self.character_id = character_id

    def store(self, key, value):
        with edit_json(self.storage_path, {}) as data:
            data[key] = value

    def retrieve(self, key, default=None):
        return load_json(self.storage_path, {}).get(key, default)
