"""The model under measure (#197): what each request took, from the clock and from what was counted."""
import time

from modules import usage


def _tokens() -> tuple:
    rows = [row for day in usage.read()["days"].values() for row in day.values()]
    return tuple(sum(row[field] for row in rows) for field in ("input_tokens", "output_tokens"))


class Meter:
    """Wraps the handed-in client; `take` returns and forgets the calls since the last one."""
    def __init__(self, client):
        self.client, self.calls = client, []

    async def ask(self, prompt: str) -> str:
        before, started = _tokens(), time.monotonic()
        try:
            reply = str(await self.client.generate_response(prompt))
        except (TimeoutError, OSError, ValueError) as error:
            reply = f"Error: {type(error).__name__}"
        spent = [after - old for after, old in zip(_tokens(), before)]
        self.calls.append((reply, (time.monotonic() - started) * 1000, *spent))
        return "" if reply.startswith("Error:") else reply

    def take(self) -> tuple:
        """(replies, milliseconds, tokens in, tokens out); tokens are None when nothing was counted."""
        calls, self.calls = self.calls, []
        replies, ms, given, made = (list(column) for column in zip(*calls)) if calls else ([], [], [], [])
        return replies, round(sum(ms)), sum(given) or None, sum(made) or None
