"""The `week` scenario with her home on, and what her thoughts left in her stores (#191).

Run as a program: her_week.py SEED. Prints one JSON object."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts import scenario_run  # noqa: E402


def _stores() -> dict:
    from modules.inner_world import store
    from modules.inner_world.home import load_home
    from modules.soul.goals.commitment import read_state
    from modules.soul.goals.goals import get_goal_store
    from modules.soul.identity_state.identity_state import get_identity_state

    home = store.read_state("sarah", load_home())
    return {"opinions": list(get_identity_state("sarah").to_dict()["opinions"]),
            "wants": [g["cause"]["why"] for g in get_goal_store("sarah").list_goals(limit=10 ** 6)
                      if (g.get("cause") or {}).get("kind") == "home"],
            "planned": sum(row["reason"].startswith("She had it in mind to") for row in home["history"]),
            "to_tell": [row[0] for row in read_state("sarah").get("to_tell", [])]}


def week(seed: int) -> dict:
    scenario = json.loads((scenario_run.SCENARIOS / "week.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="week-") as home:
        scenario_run._prepare(home, seed)
        from scripts import scenario_world
        found = scenario_world.live(scenario, 7, seed, 24.0)
        from modules.soul.reflection_log.reflection_log import get_reflection_log_store
        entries = {e["id"]: e for e in get_reflection_log_store("sarah").list()}
        thoughts = [{"line": line, **entries.get(key, {}).get("turned", {})}
                    for key, line in found.journal.items()]
        return {"thoughts": thoughts, **_stores()}


if __name__ == "__main__":
    out = sys.stdout
    out.write(json.dumps(week(int(sys.argv[1]))) + "\n")
