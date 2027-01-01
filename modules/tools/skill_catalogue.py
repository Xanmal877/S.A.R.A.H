"""One view over the tools she has (#136): nothing here is a second registry or store."""
import ast
from contextvars import ContextVar
import hashlib
from importlib.util import find_spec
import inspect
import json
import os
from pathlib import Path
import shutil
import textwrap

from modules.soul.action_proposals.action_proposals import get_risk_category
from modules.soul.experience import postconditions
from modules.tools.tool_groups import group_of
from modules.tools.tool_registry import registry

DATA = Path(__file__).with_name("skills.json")
CODE = Path(__file__).resolve().parents[2]
# (what the asking request may use, whether its model is local): set by the orchestrator.
ASKER = ContextVar("skill_asker", default=None)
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


def origin(func) -> str:
    """The file its code is in. Tools are registered by that code; none is loaded from anywhere else."""
    path = Path(inspect.getsourcefile(inspect.unwrap(func))).resolve()
    return path.relative_to(CODE).as_posix() if path.is_relative_to(CODE) else f"outside her code: {path}"


def route_kinds() -> tuple:
    """(routes on this computer, cloud routes): each API she knows, asked as the client routes it."""
    from modules import model_capabilities
    from modules.llmClient import LLMClient

    local, cloud = [], []
    for api in model_capabilities.load()["api_types"]:
        plain, tagged = (LLMClient(api_type=api, model=model).route for model in ("any", "any:cloud"))
        if plain == "local":
            local.append(api)
        if "cloud" in (plain, tagged):
            cloud.append(f"{api} (:cloud tags)" if plain == "local" else api)
    return local, cloud


def routes(name, kinds=None) -> str:
    """Which model routes may use it here, by the rules the orchestrator enforces."""
    from modules.files import shared
    from modules.system import check_machine
    from modules.tools import tool_orchestrator as gate

    local, cloud = (", ".join(found) for found in (kinds or route_kinds()))
    every = f"every model route: {local} on this computer; {cloud} in the cloud"
    if name in gate.SHARED_FILE_TOOLS:
        marked = "" if shared.any_cloud_folder() else ", and you marked none"
        return f"on this computer ({local}); cloud ({cloud}) only for folders you marked cloud{marked}"
    if name in gate.LOCAL_ONLY_TOOLS:
        return f"only a model on this computer ({local}); no cloud route"
    if name in gate.COMMAND_TOOLS:
        return f"{every}, which gets none of its output"
    if name == check_machine.TOOL:
        kept = "".join(f"; {topic} only on this computer, and never unattended"
                       for topic, row in check_machine.TOPICS.items() if not row.cloud)
        return f"{every}{kept}"
    if name == "browser_navigate" or name in gate.BROWSER_PAGE_TOOLS:
        return f"{every}, which is refused pages of this computer or its network"
    return every


def version(info) -> str:
    text = _source(info["func"]) + json.dumps(info["args_schema"], sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def _piper_voice():
    from modules.audio.tts import DEFAULT_VOICE, VOICES_DIR

    return Path(VOICES_DIR, f"{DEFAULT_VOICE}.onnx").exists()


def _remember_on():
    from modules.memory import remember

    return remember.enabled()


def _shared_folder():
    from modules.files import shared

    return bool(shared.load())


def _ollama_key():
    from modules import ollama_key

    return ollama_key.read() is not None


_SETTINGS = {
    "ollama_key": ("your saved Ollama key (sarah_ctl.py ollama-key)", _ollama_key),
    "piper_voice": ("a downloaded Piper voice", _piper_voice),
    "remember_on": ("saving your own words turned on (sarah_ctl.py remember on)", _remember_on),
    "shared_folder": ("a shared folder (sarah_ctl.py files share)", _shared_folder),
}


def _display():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _session_bus():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS")
                or (runtime and os.path.exists(os.path.join(runtime, "bus"))))


_SESSIONS = {"display": ("a graphical display", _display), "bus": ("a desktop session bus", _session_bus)}


def _installed(module) -> bool:
    return find_spec(module) is not None


def _need(need, installed):
    """(what it is, whether it is there; None when only running it could tell)."""
    ((kind, value),) = need.items()
    if kind == "program":
        return f"program {' or '.join(value)}", any(map(shutil.which, value))
    if kind == "module":
        return f"Python package {value}", installed(value)
    if kind == "service":
        return f"a running {value}", None
    what, present = (_SETTINGS if kind == "setting" else _SESSIONS)[value]
    return what, present()


def needs(name, installed=_installed, rows=None) -> list:
    """[(what, True, False or None)] for one tool, without running it or any process."""
    row = (data() if rows is None else rows).get(name, {})
    return [_need(need, installed) for need in row.get("needs", [])]


def missing(found) -> list:
    return [what for what, there in found if there is False]


def unusable(installed=_installed) -> dict:
    """{what is missing: [tools that cannot work here without it]}."""
    rows, found = data(), {}
    for name in rows:
        for what in missing(needs(name, installed, rows)):
            found.setdefault(what, []).append(name)
    return found


def entry(name) -> dict:
    read_back = {*postconditions.TABLE, *postconditions.FILE_CHANGES}
    info = registry.get_tool(name)
    extra = data().get(name, {})
    return {"name": name, "description": info["description"], "input": info["args_schema"],
            "output": _output(info["func"]), "from": origin(info["func"]),
            "routes": routes(name), "group": group_of(name), "permission": permissions(name),
            "check": ("its effect is read back afterwards" if name in read_back
                      else "its effect is not checked"),
            "version": version(info), "needs": needs(name), "example": extra.get("example")}
