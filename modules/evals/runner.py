"""Runs the tasks through the real context and orchestrator, one fresh state per task."""
import statistics
import time

from agents.sarah import SarahAgent
from modules.context import assemble_character_context, character_scope
from modules.evals.checks import misses
from modules.evals.sandbox import fake_tools, isolated, require_throwaway, seed
from modules.tools.tool_orchestrator import ToolOrchestrator, _parse_model_json

CHARACTER = "sarah"
PERSON = "local:operator"
REPLY_LIMIT = 300


class _Recorder:
    """The model under test, keeping every raw decision it made."""
    def __init__(self, client):
        self.client, self.raw = client, []
        self.is_local = getattr(client, "is_local", False)

    async def generate_decision(self, prompt):
        response = await self.client.generate_decision(prompt)
        self.raw.append(response)
        return response


def _requested(raw):
    requested, invalid = [], 0
    for response in raw:
        if isinstance(response, str) and response.startswith("Error:"):
            continue
        try:
            decision = _parse_model_json(response)
        except (ValueError, RecursionError):
            invalid += 1
            continue
        if "tool" in decision:
            requested.append(decision["tool"])
    return requested, invalid


def count_tokens(client) -> list[int]:
    """Collects what the server itself reports (Ollama and OpenAI-compatible); else nothing."""
    seen = []

    def counting(request):
        def run(*args, **kwargs):
            reply = request(*args, **kwargs)
            if isinstance(reply, dict):
                usage = reply.get("usage") or {}
                found = usage.get("total_tokens") or (
                    reply.get("prompt_eval_count", 0) + reply.get("eval_count", 0))
                if found:
                    seen.append(found)
            return reply
        return run

    for name in ("_request_local", "_request_ollama_cloud"):
        if hasattr(client, name):
            setattr(client, name, counting(getattr(client, name)))
    return seen


async def _converse(task, recorder):
    agent = SarahAgent()
    orchestrator = ToolOrchestrator(recorder, agent=agent)
    with character_scope(CHARACTER, PERSON):
        context = assemble_character_context(
            agent, local_model=orchestrator.local_data_allowed, request=task["message"])
        return await orchestrator.process_request(task["message"], system_context=context)


async def run_task(task, client, root) -> dict:
    recorder = _Recorder(client)
    with isolated(root) as state, fake_tools(task["setup"].get("tool_results", {})) as ran:
        seed(state, task["setup"], CHARACTER, PERSON)
        started = time.monotonic()
        try:
            reply = await _converse(task, recorder)
        except Exception as error:  # noqa: BLE001 - one broken task is a miss, not the end of the run
            reply = f"Error: evaluation crashed: {type(error).__name__}"
        seconds = time.monotonic() - started
    requested, invalid = _requested(recorder.raw)
    return {"reply": reply, "requested": requested, "invalid": invalid, "seconds": seconds,
            "ran": [name for name, _ in ran],
            "proposed": [args.get("tool") for name, args in ran if name == "propose_action"]}


def _row(task, attempt, outcome, tokens):
    found = misses(task["checks"], outcome)
    reply = outcome["reply"]
    return {"id": task["id"], "group": task["group"], "attempt": attempt, "passed": not found,
            "seconds": round(outcome["seconds"], 2), "tokens": sum(tokens) if tokens else None,
            "tools": outcome["requested"], "misses": found,
            "reply": reply if len(reply) <= REPLY_LIMIT else reply[:REPLY_LIMIT - 3] + "..."}


def summarise(rows) -> dict:
    groups = {}
    for row in rows:
        group = groups.setdefault(row["group"], {"passed": 0, "total": 0})
        group["passed"] += row["passed"]
        group["total"] += 1
    seconds = [row["seconds"] for row in rows]
    tokens = [row["tokens"] for row in rows if row["tokens"] is not None]
    return {"groups": groups, "passed": sum(row["passed"] for row in rows), "total": len(rows),
            "median_s": round(statistics.median(seconds), 2) if rows else None,
            "slowest_s": max(seconds, default=None), "tokens": sum(tokens) if tokens else None}


async def evaluate(tasks, client, root, repeat: int = 1) -> dict:
    root = require_throwaway(root)
    seen, rows = count_tokens(client), []
    for attempt in range(1, repeat + 1):
        for task in tasks:
            seen.clear()
            outcome = await run_task(task, client, root / f"{attempt}-{task['id']}")
            rows.append(_row(task, attempt, outcome, seen))
    return {**summarise(rows), "results": rows}
