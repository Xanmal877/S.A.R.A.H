import os
from datetime import datetime

from modules.memory import local_mark
from modules.memory.json_file_store import edit_json, load_json, state_dir, strings


class ChangeHistory:
    """
    Records every modification Sarah makes to the system.
    """

    def __init__(self, history_path=None, character_id: str = "sarah"):
        # Per-character history (~/.sarah/state/{character_id}/history.json)
        # so each character keeps its own change log instead of a shared one.
        self.history_path = history_path or os.path.join(
            state_dir(character_id), "history.json"
        )
        self.history_path = os.path.expanduser(self.history_path)

    def record(self, request, action, result, files_changed=None, backup_path=None):
        entry = {
            "timestamp": datetime.now().isoformat(),
            "request": request,
            "action": action,
            "result": result,
            "files_changed": files_changed or [],
            "backup_path": backup_path
        }
        with edit_json(self.history_path, []) as logs:
            logs.append(local_mark.mark(entry))

    def erase_where(self, quoted) -> int:
        with edit_json(self.history_path, []) as logs:
            kept = [entry for entry in logs if not any(map(quoted, strings(entry)))]
            removed = len(logs) - len(kept)
            logs[:] = kept
        return removed

    def get_recent(self, limit=10):
        seen = local_mark.visible(load_json(self.history_path, []))
        return local_mark.Kept(local_mark.visible(seen[-limit:]), seen.kept)
