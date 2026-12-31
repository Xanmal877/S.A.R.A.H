#!/usr/bin/env python3
"""Watch her live in the simulated home, in accelerated time: no daemon, no model, a throwaway state root."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.inner_world import daemon, store  # noqa: E402
from modules.inner_world.choice import chosen, rank_actions  # noqa: E402
from modules.inner_world.home import load_home  # noqa: E402
from modules.inner_world.life import InnerLife  # noqa: E402
from modules.inner_world.world import clock_text, weather_at  # noqa: E402
from modules.soul.mental_state.mental_state import MentalState  # noqa: E402
from modules.soul.persistence import load_mental_state, save_mental_state  # noqa: E402

CHARACTER = "sarah"
TRAITS = ("energy", "mind", "nature", "tactics", "identity")
SARAH = (70, 90, 60, 30, 80)
OTHER = (30, 20, 40, 80, 30)
CALM = {"hunger": 0.05, "thirst": 0.05, "fatigue": 0.2, "boredom": 0.0, "loneliness": 0.0}
# The daemon ages her needs 0.1 s for every real second; the demo keeps that ratio.
MENTAL_PER_WORLD_SECOND = 0.1


def fresh_mind(traits):
    mind = MentalState()
    for name, value in zip(TRAITS, traits):
        setattr(mind.mbti, name, value)
    mind.startup(False, {"needs": CALM})
    return mind


def cloudy_seed(home):
    """The first seed whose first two weather periods are not clear, so the demo can disappoint her."""
    period = home["weather"]["period_seconds"]
    return next(seed for seed in range(10000)
                if "clear" not in (weather_at(home, seed, 0), weather_at(home, seed, period)))


def fresh_life(home, seed):
    state = store.initial_state(home, CHARACTER)
    state["seed"] = seed
    return InnerLife(home, state)


def step(life, mind):
    mind.tick(MENTAL_PER_WORLD_SECOND)
    life.tick(1.0, mind)


def say(life, text):
    print(f"  {clock_text(life.home, life.state['world_seconds'])}  {text}")


def needs_text(mind):
    return ", ".join(f"{name} {getattr(mind.needs, name):.2f}" for name in ("boredom", "thirst", "fatigue"))


def until_she_chooses(life, mind, narrate):
    while life.state["activity"] is None:
        if narrate and life.state["world_seconds"] % 600 == 0:
            say(life, f"nothing calls her yet ({needs_text(mind)})")
        step(life, mind)
    return dict(life.state["activity"])


def until_done(life, mind):
    count = len(life.state["history"])
    while len(life.state["history"]) == count:
        step(life, mind)
    return life.state["history"][-1]


def numbers_text(numbers):
    return ", ".join(f"{key} {value:.2f}" for key, value in numbers.items())


def first_choice(home, seed):
    print("\n1. A need rises until she acts by herself")
    life, mind = fresh_life(home, seed), fresh_mind(SARAH)
    start = mind.needs.boredom
    activity = until_she_chooses(life, mind, narrate=True)
    say(life, f"She gets up. {needs_text(mind)}")
    print("\n2. The reason, in words and numbers")
    print(f"  {activity['reason']}\n  numbers: {numbers_text(activity['numbers'])}")
    return life, mind, activity, mind.needs.boredom > start


def other_personality(home, seed):
    print(f"\n3. The same home, the same start, a different personality {dict(zip(TRAITS, OTHER))}")
    life, mind = fresh_life(home, seed), fresh_mind(OTHER)
    activity = until_she_chooses(life, mind, narrate=False)
    say(life, activity["reason"])
    return activity


def disappointment(life, mind):
    print("\n4. It turns out differently than she hoped")
    row = until_done(life, mind)
    say(life, f"{row['label']}: {'it worked' if row['succeeded'] else 'it did not work'}. {row['noticed']}")
    say(life, f"She learns: {row['learned']}")
    while life.state["world_seconds"] < life.state["next_decision"]:
        step(life, mind)
    later = until_she_chooses(life, mind, narrate=False)
    telescope = next(r for r in life.rank(mind) if r["id"] == "stargaze")
    forgetting = chosen(rank_actions(
        life.home, needs=mind.needs.to_dict(), drives=mind.drives.to_dict(), traits=mind.mbti.to_dict(),
        position=tuple(life.state["position"]), objects=life.state["objects"], facts={},
        last_done=life.state["last_done"], now=life.state["world_seconds"]))
    say(life, f"Without that knowledge she would: {forgetting and forgetting['label']} "
              f"(pull {forgetting['pull'] if forgetting else 0:.2f})")
    say(life, f"Knowing it, she does: {home_label(life, later['action'])}")
    say(life, later["reason"])
    say(life, f"The telescope is left out: {telescope['blocked']}")
    changed = bool(telescope["blocked"] and forgetting and forgetting["id"] == "stargaze" != later["action"])
    return row, changed


def home_label(life, action):
    return life.home["actions"][action]["label"]


def live_on(life, mind, hours):
    print(f"\n5. {hours:g} more hours of her own")
    end = life.state["world_seconds"] + hours * 3600
    seen = life.state["history"][-1]["at"]
    while life.state["world_seconds"] < end:
        step(life, mind)
        history = life.state["history"]
        if history and history[-1]["at"] > seen:
            seen = history[-1]["at"]
            say(life, f"{history[-1]['label']}: {history[-1]['noticed']}")
    changed = {f"{name}.{key}": value for name, fields in life.state["objects"].items()
               for key, value in fields.items() if value != life.home["state"][name][key]}
    print(f"  what is different in the home now: {changed}")
    return changed


def mind_from_disk():
    mind = MentalState()
    mind.startup(False, load_mental_state(CHARACTER))
    return mind


def live_world(home):
    now = [0.0]
    world = daemon.LiveWorld(CHARACTER, home, clock=lambda: now[0])
    mind = mind_from_disk()

    def run(seconds):
        for _ in range(seconds):
            now[0] += 1.0
            mind.tick(MENTAL_PER_WORLD_SECOND)
            world.tick(mind)

    return world, mind, run


def snapshot(state):
    activity = state["activity"] or {}
    return {"action": activity.get("action"), "progress": activity.get("progress"),
            "world_seconds": state["world_seconds"], "history": len(state["history"])}


def child_stop(home):
    """Lives until she is halfway through something, saves as the daemon does, then dies hard."""
    world, mind, run = live_world(home)
    state = world.life.state
    run(1)
    while not (state["activity"] and state["activity"]["phase"] == "doing"
               and state["activity"]["progress"] >= home["actions"][state["activity"]["action"]]["seconds"] / 2):
        run(1)
    save_mental_state(mind, CHARACTER)
    world.save()
    print(json.dumps(snapshot(state)), flush=True)
    os.kill(os.getpid(), signal.SIGKILL)


def child_resume(home):
    world, _, run = live_world(home)
    state = world.life.state
    result = {"loaded": snapshot(state)}
    run(1)
    store.set_paused(CHARACTER, True)
    before = snapshot(state)
    run(600)
    result["paused_held"] = state["paused"] and snapshot(state) == before
    store.set_paused(CHARACTER, False)
    run(1)
    while len(state["history"]) == result["loaded"]["history"]:
        run(1)
    result["finished"] = state["history"][-1]
    print(json.dumps(result), flush=True)


def run_child(name):
    child = subprocess.run([sys.executable, "-B", __file__, "--child", name],
                           capture_output=True, text=True, timeout=15)
    if not child.stdout.strip():
        raise RuntimeError(f"child {name} said nothing: {child.stderr[-2000:]}")
    return child.returncode, json.loads(child.stdout)


def stop_and_resume(life, mind):
    print("\n6. A hard stop in the middle of something, then a new process (with a pause on the way)")
    save_mental_state(mind, CHARACTER)
    store.save_state(CHARACTER, life.state)
    code, stopped = run_child("stop")
    label = home_label(life, stopped["action"])
    print(f"  process 1 was killed (signal {-code}) while doing: {label}, at {stopped['progress']:.0f} s")
    _, resumed = run_child("resume")
    loaded = resumed["loaded"]
    print(f"  process 2 loaded: {label}, at {loaded['progress']:.0f} s")
    print(f"  paused for 600 s: {'nothing moved' if resumed['paused_held'] else 'IT MOVED'}")
    print(f"  resumed and finished: {resumed['finished']['noticed']}")
    return (code == -signal.SIGKILL and stopped == loaded and loaded["progress"] > 0,
            resumed["paused_held"], resumed["finished"]["action"] == stopped["action"])


def renewed_thing(home, seed):
    print("\n7. The shelf is finished; later something new is on it")
    life, mind = fresh_life(home, seed), fresh_mind(SARAH)
    life.state["objects"]["bookshelf"]["read"] = 12
    while life.state["world_seconds"] < 7 * 86400:
        mind.tick(60 * MENTAL_PER_WORLD_SECOND)
        life.tick(60, mind)
        row = life.state["history"][-1] if life.state["history"] else {}
        if row.get("action") == "read_book" and "box 2" in row["noticed"]:
            say(life, row["noticed"])
            return True
    return False


def stargaze_under_cloud(life):
    life.state.update(position=[8, 0], activity={
        "action": "stargaze", "phase": "doing", "walked": 0.0, "progress": 0.0,
        "started": life.state["world_seconds"], "reason": "a clear night, she thought", "numbers": {}})
    life.tick(life.home["actions"]["stargaze"]["seconds"], fresh_mind(SARAH))
    say(life, life.state["history"][-1]["noticed"])


def next_choice(life, tries, loneliness):
    """What she picks an hour later, once what she saw of the sky is out of date."""
    mind = fresh_mind(SARAH)
    mind.needs.boredom, mind.needs.loneliness = 0.5, loneliness
    mind.drives.calculate_all(mind.needs, mind.mbti)
    later = InnerLife(life.home, {**life.state, "tries": tries, "familiar": {}, "activity": None,
                                  "facts": dict(life.state["facts"]), "next_decision": 0.0,
                                  "world_seconds": life.state["world_seconds"] + 3700})
    later.tick(0.5, mind)
    return later.state["decision"]["action"]


def wrong_expectation(home, seed):
    print("\n8. She was wrong about what to expect, and chooses differently for it")
    life = fresh_life(home, seed)
    hopeful = {name: [True, True] for name in home["actions"]}
    life.state["tries"] = dict(hopeful)
    stargaze_under_cloud(life)
    surprised = life.state["history"][-1]["surprise"] > 0.6
    for _ in range(2):
        stargaze_under_cloud(life)
    for step_ in range(1000):
        before = next_choice(life, hopeful, step_ / 1000)
        after = next_choice(life, life.state["tries"], step_ / 1000)
        if before == "stargaze" != after:
            say(life, f"At loneliness {step_ / 1000:.2f}, still hopeful she would {home_label(life, before)}; "
                      f"having been let down she will {home_label(life, after)}.")
            return surprised
    return False


def story(home, hours):
    seed = cloudy_seed(home)
    print(f"Her simulated home. Weather seed {seed}, picked so the first evening is cloudy.")
    life, mind, first, rose = first_choice(home, seed)
    other = other_personality(home, seed)
    row, changed_choice = disappointment(life, mind)
    changes = live_on(life, mind, hours)
    restarted, paused, finished = stop_and_resume(life, mind)
    renewal = [
        ("a finished thing was renewed and she used it again", renewed_thing(home, seed)),
        ("a wrong expectation changed the next choice", wrong_expectation(home, seed)),
    ]
    return renewal, [
        ("a rising need made her act with no prompt or model", rose),
        ("the decision is stored with its reason and numbers", bool(first["reason"] and first["numbers"])),
        ("another personality chose something else", other["action"] != first["action"]),
        ("the world decided the result, not her hope", not row["succeeded"]),
        ("the result changed the world and what she knows", bool(row["learned"] and changes)),
        ("that knowledge changed a later choice", changed_choice),
        ("a killed process resumed at the same progress", restarted),
        ("a pause held everything still", paused),
        ("the interrupted action was finished after resume", finished),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=float, default=4, help="extra simulated hours in part 5")
    parser.add_argument("--child", choices=("stop", "resume"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        {"stop": child_stop, "resume": child_resume}[args.child](load_home())
        return 0
    before = os.environ.get("SARAH_STATE_DIR")
    with tempfile.TemporaryDirectory(prefix="inner-world-demo-") as root:
        os.environ["SARAH_STATE_DIR"] = root
        try:
            renewal, results = story(load_home(), args.hours)
        finally:
            os.environ.pop("SARAH_STATE_DIR")
            if before is not None:
                os.environ["SARAH_STATE_DIR"] = before
    print("\nExit criteria")
    for name, passed in results:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    print("\nRenewal criteria")
    for name, passed in renewal:
        print(f"  {'MET' if passed else 'FAIL'}  {name}")
    return 0 if all(passed for _, passed in results + renewal) else 1


if __name__ == "__main__":
    raise SystemExit(main())
