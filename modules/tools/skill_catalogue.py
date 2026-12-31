"""One view over the tools she has (#136): nothing here is a second registry or store."""
import ast
import hashlib
import inspect
import json
from pathlib import Path
import textwrap

from modules.soul.action_proposals.action_proposals import get_risk_category
from modules.soul.experience import postconditions
from modules.tools.tool_groups import group_of
from modules.tools.tool_registry import registry

DATA = Path(__file__).with_name("skills.json")
_PERMISSION = {"readonly": "read-only: runs without approval", "ordinary": "runs without approval",
               "approval_required": "needs your approval for each run"}
_STRUCTURED = ("bool", "dict", "list", "tuple")


def data() -> dict:
    """What cannot be derived: {tool: {"needs": [...], "example": {...}}}."""
    return json.loads(DATA.read_text(encoding="utf-8"))


def _source(func) -> str:
    try:
        return textwrap.dedent(inspect.getsource(func))
    except (OSError, TypeError):
        return getattr(func, "__qualname__", "")


def _output(func) -> str:
    hint = inspect.signature(func).return_annotation
    if getattr(hint, "__name__", hint) in _STRUCTURED:
        return "structured"
    try:
        returns = [node.value for node in ast.walk(ast.parse(_source(func))) if isinstance(node, ast.Return)]
    except SyntaxError:
        returns = []
    return "structured" if any(isinstance(value, (ast.Dict, ast.List)) for value in returns) else "text"


def permissions(name) -> list:
    """Read from the tables the orchestrator enforces."""
    from modules.tools import tool_orchestrator as gate

    found = [_PERMISSION[get_risk_category(name)]]
    if name not in gate._OBSERVE_ALLOWLIST:
        found.append("never unattended")
    if name in gate.SHARED_FILE_TOOLS:
        found.append("local model only, except folders you marked cloud")
    elif name in gate.LOCAL_ONLY_TOOLS:
        found.append("local model only")
    if name in gate.COMMAND_TOOLS:
        found.append("its output is withheld from a cloud model")
    return found


def version(info) -> str:
    text = _source(info["func"]) + json.dumps(info["args_schema"], sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def entry(name) -> dict:
    info = registry.get_tool(name)
    extra = data().get(name, {})
    return {"name": name, "description": info["description"], "input": info["args_schema"],
            "output": _output(info["func"]), "group": group_of(name), "permission": permissions(name),
            "check": ("its effect is read back afterwards" if name in postconditions.TABLE
                      else "its effect is not checked"),
            "version": version(info), "needs": extra.get("needs", []), "example": extra.get("example")}
