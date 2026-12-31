import os

from modules.memory import local_mark
from modules.memory.json_file_store import edit_json, load_json, state_dir, strings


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

    def marks_path(self):
        """Beside memory.json, whose keys are all the model's own."""
        return self.storage_path + ".local_only"

    def marked(self) -> dict:
        return load_json(self.marks_path(), {})

    def clear_mark(self, key) -> bool:
        with edit_json(self.marks_path(), {}) as marks:
            return marks.pop(key, None) is not None

    def store(self, key, value):
        marks = self.marked()
        marked = local_mark.stamp({local_mark.FIELD: marks.get(key)})
        if marked != (key in marks):
            with edit_json(self.marks_path(), {}) as saved:
                saved.pop(key, None)
                if marked:
                    saved[key] = True
        with edit_json(self.storage_path, {}) as data:
            data[key] = value

    def erase_where(self, quoted) -> int:
        """Drop every entry whose key or value, at any depth, `quoted` matches."""
        with edit_json(self.storage_path, {}) as data:
            doomed = [key for key, value in data.items() if quoted(key) or any(map(quoted, strings(value)))]
            for key in doomed:
                del data[key]
        for key in doomed:
            self.clear_mark(key)
        return len(doomed)

    def retrieve(self, key, default=None):
        return load_json(self.storage_path, {}).get(key, default)
