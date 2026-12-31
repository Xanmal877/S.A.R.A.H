"""`python -m tests.soak --days 14 --seed 1`: a throwaway home, a controlled clock, a report."""
import argparse
import json
import os
import pickle
import sys
import tempfile
import time


def _prepare(home):
    """Before any application import: the state root, the time zone and the clock."""
    os.environ.update(HOME=home, SARAH_STATE_DIR=os.path.join(home, ".sarah"), TZ="America/New_York",
                      SARAH_AUTONOMOUS_ROUNDS_PER_HOUR="2")
    time.tzset()
    os.makedirs(os.path.join(home, ".sarah"), mode=0o700)
    with open(os.path.join(home, ".sarah", "hive_config.json"), "w", encoding="utf-8") as stream:
        json.dump({"model": "gemma4:e4b", "api_type": "ollama", "inner_world": {"enabled": True}}, stream)
    from tests.soak import clock, world
    clock.install()
    world.isolate()


def _live(state, progress):
    """Fork one process per daemon lifetime, so a kill leaves only what is on disk."""
    from tests.soak import sim

    while not state["finished"]:
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                sim.lifetime(state, progress)
                code = 0
            finally:
                os._exit(code)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        with open(progress, "rb") as stream:
            state = pickle.load(stream)
        if code not in (0, sim.KILLED):
            state["findings"][f"a daemon process ended with code {code} on day {state['day']}"] += 1
            break
    return state


def _table(sizes):
    days = sorted(sizes)
    names = sorted({name for day in days for name in sizes[day]})
    print(f"{'file (bytes/count)':52}" + "".join(f"{'day ' + str(d):>16}" for d in days))
    for name in names:
        cells = (sizes[day].get(name) for day in days)
        print(f"{name[:52]:52}" + "".join(f"{f'{c[0]}/{c[1]}' if c else '-':>16}" for c in cells))


def _report(state, took):
    print(f"soak: {state['days']} days, seed {state['seed']}, {state['ticks']} ticks, "
          f"{state['kills']} kills, {took:.0f} s")
    print("requests:", dict(state["requests"]))
    print("largest prompt (chars):", dict(state["prompts"]))
    print("traced memory (bytes) by day:", state["memory"])
    _table(state["sizes"])
    for title, key, limit in (("notes", "notes", 20), ("warnings", "warnings", 40), ("FINDINGS", "findings", 60)):
        print(f"--- {title} ({len(state[key])})")
        for text, count in state[key].most_common(limit):
            print(f"{count:6}  {text}")


def main():
    parser = argparse.ArgumentParser(prog="soak")
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    began = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="soak-") as home:
        _prepare(home)
        from tests.soak import sim
        state = _live(sim.new_state(args.days, args.seed), os.path.join(home, "progress.pickle"))
        _report(state, time.perf_counter() - began)
    return 1 if state["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
