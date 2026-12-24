"""Background check that the character can really save state and reach her model."""
import asyncio
import json
from pathlib import Path
import time
import uuid

from modules.llmClient import LLMClient
from modules.memory.json_file_store import state_dir, write_json_atomic


STUCK_AFTER_S = 30.0


def _storage_status(character_id) -> str:
    try:
        path = Path(state_dir(character_id)) / ".health.json"
        token = uuid.uuid4().hex
        write_json_atomic(path, {"token": token})
        return "ok" if json.loads(path.read_text())["token"] == token else "failed"
    except (OSError, ValueError, KeyError):
        return "failed"


class RuntimeHealth:
    """`poll` starts a check without blocking the tick; `status` holds the last result."""

    def __init__(self, client, character_id):
        self.client = client
        self.character_id = character_id
        self.status = {}
        self._task = None
        self._started = 0.0

    def poll(self, reasoning: bool = True) -> None:
        if self._task is not None and not self._task.done():
            if time.monotonic() - self._started >= STUCK_AFTER_S:  # Excludes suspend.
                self.status = {"storage_status": "failed", "model_status": "failed"}
            return
        self._started = time.monotonic()
        self._task = asyncio.create_task(self._check(reasoning))

    async def _check(self, reasoning) -> None:
        storage = await asyncio.to_thread(_storage_status, self.character_id)
        model = "disabled"
        if reasoning:
            if not isinstance(self.client, LLMClient):
                model = "unknown"
            elif self.client.route == "unsupported":
                model = "blocked"
            elif self.client.capability_gaps("decide"):
                model = "unsupported"
            else:
                model = await asyncio.to_thread(self.client.probe)
        self.status = {"storage_status": storage, "model_status": model}

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
