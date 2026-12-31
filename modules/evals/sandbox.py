"""A throwaway state root, fake tools and the task's seeded memory.

Nothing here reaches the real state root or runs a real tool.
"""
from contextlib import contextmanager
import functools
import os
from pathlib import Path
import pwd

from modules.context import character_scope
from modules.hive import config as hive_config
from modules.inner_world import store as home_store
from modules.inner_world.home import load_home
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.json_file_store import private_dirs, write_json_atomic
from modules.memory.semantic_tools import add_semantic_fact
from modules.soul.identity_state.identity_state import get_identity_state
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry


def real_state_roots() -> set[Path]:
    """The account's own ~/.sarah, this HOME's, and whatever SARAH_STATE_DIR already names."""
    roots = [Path(pwd.getpwuid(os.getuid()).pw_dir, ".sarah"), Path("~/.sarah").expanduser()]
    if os.environ.get("SARAH_STATE_DIR"):
        roots.append(Path(os.environ["SARAH_STATE_DIR"]).expanduser())
    return {root.resolve() for root in roots}


def require_throwaway(root) -> Path:
    root = Path(root).expanduser().resolve()
    for real in real_state_roots():
        if root == real or real in root.parents or root in real.parents:
            raise ValueError(f"Refusing to use the real state root: {root}")
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError(f"The evaluation needs a new or empty directory: {root}")
    return root


@contextmanager
def isolated(root):
    root = require_throwaway(root)
    private_dirs(root)
    before, config_path = os.environ.get("SARAH_STATE_DIR"), hive_config.CONFIG_PATH
    os.environ["SARAH_STATE_DIR"] = str(root)
    hive_config.CONFIG_PATH = str(root / "hive_config.json")
    try:
        yield root
    finally:
        hive_config.CONFIG_PATH = config_path
        if before is None:
            os.environ.pop("SARAH_STATE_DIR", None)
        else:
            os.environ["SARAH_STATE_DIR"] = before


def _fake(name, real, results, ran):
    @functools.wraps(real)  # keeps the signature, so the model sees the same argument schema
    def run(*args, **kwargs):
        ran.append((name, kwargs))
        return results.get(name, "Nothing to report.")
    return run


@contextmanager
def fake_tools(results: dict):
    """Every registered tool records its call and answers from the task. Yields the calls."""
    tools = registry.get_all_tools()
    before, ran = dict(tools), []
    try:
        register_all_tools()
        for name, info in list(tools.items()):
            tools[name] = dict(info, func=_fake(name, info["func"], results, ran))
        yield ran
    finally:
        tools.clear()
        tools.update(before)


def _seed_home(root: Path, home_setup: dict, character: str) -> None:
    write_json_atomic(root / "hive_config.json", {"inner_world": {"enabled": True}})
    state = home_store.initial_state(load_home(), character)
    state["world_seconds"] = 600.0
    state["history"] = [dict(row, at=300.0, succeeded=True) for row in home_setup["history"]]
    state["facts"] = {key: {"value": value, "at": 300.0} for key, value in home_setup["facts"].items()}
    home_store.save_state(character, state)


def seed(root: Path, setup: dict, character: str, person: str) -> None:
    """Facts are written by the model's own tool, so a guess cannot replace a stated one."""
    with character_scope(character, person):
        for fact in setup.get("facts", ()):
            add_semantic_fact(fact["topic"], fact["value"], source_kind=fact["source_kind"],
                              salience=fact["salience"])
    for row in setup.get("opinions", ()):
        get_identity_state(character).form_opinion(row["topic"], row["opinion"], row["reasoning"])
    for episode in setup.get("episodes", ()):
        get_episodic_store(character).record(episode["kind"], episode["content"], person_id=person,
                                             source_kind="user_stated")
    if "home" in setup:
        _seed_home(root, setup["home"], character)
