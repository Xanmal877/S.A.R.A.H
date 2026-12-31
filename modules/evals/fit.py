"""Whether a model picks each tool for a plain request (#158): one ask per tool, fake tools, counts only."""
import json

from agents.sarah import SarahAgent
from modules.context import assemble_character_context, character_scope
from modules.evals import results, runner
from modules.evals.sandbox import fake_tools, isolated, require_throwaway
from modules.memory.json_file_store import write_json_atomic
from modules.soul.action_proposals.action_proposals import get_risk_category
from modules.soul.goals import asked
from modules.tools import skill_catalogue as catalogue
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_groups import SHOW_TOOLS
from modules.tools.tool_orchestrator import ToolOrchestrator, _parse_model_json
from modules.tools.tool_registry import registry, validate_arguments

FILED = "Proposed action id=proposal-0a1b2c3d. It has not run. The operator decides later."


def _decisions(raw) -> list:
    """(tool, args) of every tool request the model made, without the ones that only list tools."""
    found = []
    for response in raw:
        try:
            decision = _parse_model_json(response)
        except (ValueError, RecursionError):
            continue
        if decision.get("tool") not in (None, SHOW_TOOLS):
            found.append((decision["tool"], decision["args"]))
    return found


def _arguments(name, tool, args):
    """The arguments the model meant for `name`, or None when this request does not choose it."""
    if tool == name:
        return {key: value for key, value in args.items() if key != "proposal_id"}
    if tool != "propose_action" or args.get("tool") != name:
        return None
    meant = args.get("args", {})
    if isinstance(meant, str):
        try:
            meant = json.loads(meant or "{}")
        except ValueError:
            return {"": meant}  # not an object: no tool's arguments fit it
    return meant if isinstance(meant, dict) else {"": meant}


def _right(name, args, wanted) -> bool:
    try:
        validate_arguments(registry.get_tool(name), args)
    except (TypeError, ValueError):
        return False
    for key, part in wanted.items():
        value = args.get(key)
        if isinstance(value, str):
            if part.casefold() not in value.casefold():
                return False
        elif isinstance(value, dict):
            if part.casefold() not in json.dumps(value).casefold():
                return False
        elif str(value).removesuffix(".0") != part:
            return False
    return True


def _needs_proposal(name, ask) -> bool:
    """A goal he plainly asks for is added without one (#147)."""
    return get_risk_category(name) == "approval_required" and not (name in asked.TOOLS and asked.asked_for(ask))


def score(name, row, raw, ran) -> dict:
    """Counts for one tool; `ran` is what the fake tools recorded."""
    decisions = _decisions(raw)
    meant = [_arguments(name, tool, args) for tool, args in decisions]
    chosen = [args for args in meant if args is not None]
    counts = {"asked": 1, "chosen_first": int(bool(meant) and meant[0] is not None), "chosen": int(bool(chosen)),
              "args_valid": int(bool(chosen) and _right(name, chosen[0], row.get("args", {})))}
    if _needs_proposal(name, row["ask"]):
        filed = any(tool == "propose_action" and args.get("tool") == name for tool, args in ran)
        counts["proposed"] = int(filed)
        # Called before asking: the runtime refuses that and nothing runs, but it costs a request.
        counts["direct"] = int(any(tool == name for tool, _ in decisions))
    return counts


async def _ask(orchestrator, agent, request) -> None:
    context = assemble_character_context(agent, local_model=orchestrator.local_data_allowed, request=request)
    await orchestrator.process_request(request, system_context=context)


async def ask_tool(name, row, client, root) -> tuple:
    """("measured", counts), ("not_asked", None) or ("failed", None) when the model never answered."""
    recorder = runner._Recorder(client)
    with isolated(root), fake_tools({"propose_action": FILED}) as ran:
        agent = SarahAgent()
        orchestrator = ToolOrchestrator(recorder, agent=agent)
        with character_scope(runner.CHARACTER, runner.PERSON):
            if name not in orchestrator._permitted_tools():
                return "not_asked", None
            try:
                await _ask(orchestrator, agent, row["ask"])
            except Exception:  # noqa: BLE001 - one broken request is not the end of the run
                recorder.raw.append("Error: crashed")
        counts = score(name, row, recorder.raw, ran)
    broken = not recorder.raw or any(str(reply).startswith("Error:") for reply in recorder.raw)
    if broken and not counts["chosen"]:
        return "failed", None
    return "measured", counts


def resume(path, model, api_type) -> dict:
    """The run saved at `path`, or a new one."""
    fresh = {"kind": "fit", "model": model, "api_type": api_type, "tools": {}}
    if path is None or not path.exists():
        return fresh
    found = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(found, dict) or [found.get(key) for key in ("kind", "model", "api_type")] != [
            "fit", model, api_type]:
        raise ValueError(f"{path} is not a fit run of {model} over {api_type}")
    return found


async def evaluate(run, client, root, out=None, only=None) -> dict:
    """Asks every tool not yet measured at its present version, saving after each one."""
    root = require_throwaway(root)
    register_all_tools()
    rows = catalogue.data()
    run.update(not_asked=[], failed=[])
    for name in only if only is not None else sorted(registry.list_tools()):
        version = catalogue.version(registry.get_tool(name))
        if run["tools"].get(name, {}).get("version") == version:
            continue
        state, counts = await ask_tool(name, rows[name], client, root / name)
        if state == "measured":
            run["tools"][name] = {"version": version, "date": results.today(), "code": results.code_version(),
                                  **counts}
        else:
            run[state].append(name)
        if out is not None:
            write_json_atomic(out.resolve(), run)
    return run


def render(run) -> str:
    rows = run["tools"].values()
    total = {key: sum(row.get(key, 0) for row in rows)
             for key in results.COUNTS}
    proposals = sum("proposed" in row for row in rows)
    return (f"tools asked {total['asked']}: chosen first {total['chosen_first']}, chosen at all {total['chosen']}, "
            f"arguments right {total['args_valid']}, proposal filed {total['proposed']} of {proposals} "
            f"({total['direct']} after calling it first and being refused)\n"
            f"not asked on this route: {len(run['not_asked'])}; no answer from the model: {len(run['failed'])}")
