#!/usr/bin/env python3
"""Run the real daemon loop through one scripted scenario and judge it against docs/long-run-protocol.md:
scenario_run.py NAME|FILE.json [--days 7] [--seed 5] [--until 24]. Same seed, same report. Exit status 1 when a limit fails.

Throwaway home, scripted model, fake tools, no network. NAME is a file in scripts/scenarios, or give a file of your own."""
import argparse
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "scripts" / "scenarios"


def _prepare(home, seed):
    """Before any application import: the state root, the time zone, the clock and the ids."""
    os.environ.update(HOME=home, SARAH_STATE_DIR=os.path.join(home, ".sarah"), TZ="America/New_York")
    os.environ.pop("SARAH_AUTONOMOUS_ROUNDS_PER_HOUR", None)
    time.tzset()
    os.makedirs(os.path.join(home, ".sarah"), mode=0o700)
    with open(os.path.join(home, ".sarah", "hive_config.json"), "w", encoding="utf-8") as stream:
        json.dump({"model": "gemma4:e4b", "api_type": "ollama", "inner_world": {"enabled": True}}, stream)
    ids = random.Random(f"ids-{seed}")
    uuid.uuid4 = lambda: uuid.UUID(int=ids.getrandbits(128), version=4)
    from tests.soak import clock, world
    clock.install()
    world.isolate()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help=", ".join(sorted(path.stem for path in SCENARIOS.glob("*.json"))))
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--seed", type=int, default=5)
    parser.add_argument("--until", type=float, default=24.0, help="hour at which the last day ends")
    args = parser.parse_args(argv)
    if argv is None and os.environ.get("PYTHONHASHSEED") != "0":
        os.execve(sys.executable, [sys.executable, "-B", *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"})
    sys.path.insert(0, str(ROOT))
    path = Path(args.name) if args.name.endswith(".json") else SCENARIOS / f"{args.name}.json"
    if not path.is_file():
        parser.error(f"no scenario {path}")
    scenario = json.loads(path.read_text(encoding="utf-8"))
    out = sys.stdout
    with tempfile.TemporaryDirectory(prefix="scenario-") as home:
        _prepare(home, args.seed)
        import scenario_judge
        import scenario_world
        found = scenario_world.live(scenario, args.days, args.seed, args.until)
        text, passed = scenario_judge.report(path.stem, args, scenario, found)
    out.write(text)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
