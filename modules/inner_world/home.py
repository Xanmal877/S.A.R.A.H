"""Loads and checks home.json. Every object and action is data."""
import json
import math
from pathlib import Path

from modules.robotics.navigation import FakeWorld

HOME_PATH = Path(__file__).with_name("home.json")
NEEDS = ("hunger", "thirst", "fatigue", "bladder", "pain", "boredom", "loneliness", "exhaustion")
DRIVES = ("explore", "rest", "social", "focus")
TRAITS = ("energy", "mind", "nature", "tactics", "identity")
OPERATORS = ("below", "at_least", "older", "younger")


class HomeError(ValueError):
    pass


def _require(ok, message):
    if not ok:
        raise HomeError(message)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def load_home(path=None) -> dict:
    """The checked home, with `world`, `actions` and `state` added. Raises HomeError."""
    try:
        return _build(json.loads(Path(path or HOME_PATH).read_text(encoding="utf-8")))
    except HomeError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError,
            IndexError, RecursionError) as e:
        raise HomeError(f"unreadable or malformed home: {type(e).__name__}: {e}") from None


def _build(data):
    _require(data["schema_version"] == 1, "unsupported schema_version")
    _require(_number(data["clock_start"]), "clock_start must be a number")
    weather = data["weather"]
    _require(_number(weather["period_seconds"]) and weather["period_seconds"] > 0 and weather["kinds"],
             "weather needs a positive period_seconds and some kinds")
    grid = data["grid"]
    world = FakeWorld(grid["width"], grid["height"], {tuple(c) for c in grid["walls"]}, set())
    start = tuple(data["start"])
    _require(not world.is_blocked(start), f"start cell {list(start)} is not open")
    for key, fact in data["facts"].items():
        _require(isinstance(fact["says"], str) and (fact["holds"] is None or _number(fact["holds"])),
                 f"fact {key} needs says and holds")
    state = _initial_state(data["objects"])
    lists = data.get("lists", {})
    for name, rule in lists.items():
        _check_list(name, rule, state)
    names = {"night", "weather", "wet", *lists}
    actions, renewals = {}, []
    for item in data["objects"]:
        cell = tuple(item["cell"])
        _require(world.path_to(start, cell) is not None, f"unreachable cell {list(cell)} for {item['id']}")
        for rule in item.get("renews", []):
            _check_condition(item["id"], rule["when"], state, names)
            _check_effects(item["id"], rule, state, data["facts"])
            renewals.append(rule)
        for action in item["actions"]:
            _require(action["id"] not in actions, f"duplicate action id {action['id']}")
            _check_action(action, state, data["facts"], names)
            actions[action["id"]] = {**action, "object": item["id"], "cell": cell}
    _require(actions, "the home has no actions")
    return {**data, "world": world, "start": start, "actions": actions, "state": state,
            "renewals": renewals}


def _initial_state(objects):
    state = {}
    for item in objects:
        _require(item["id"] not in state and "." not in item["id"], f"bad or duplicate object id {item['id']}")
        _require(isinstance(item["name"], str), f"object {item['id']} needs a name")
        for key, value in item["state"].items():
            _require(value is None or type(value) in (bool, int, str),
                     f"state {item['id']}.{key} must be true/false, a whole number, text or null")
        state[item["id"]] = dict(item["state"])
    return state


def _check_list(name, rule, state):
    _require("." not in name and name not in ("night", "weather", "wet"), f"bad list name {name}")
    _require(isinstance(rule["items"], list) and rule["items"]
             and all(isinstance(entry, str) for entry in rule["items"]), f"list {name} needs texts")
    _require(rule["by"] == "day" or type(_state_value(name, rule["by"], state)) is int,
             f"list {name} is picked by day or by a counter")


def _check_action(action, state, facts, names):
    name = action["id"]
    _require(isinstance(action["label"], str) and isinstance(action.get("short", ""), str),
             f"{name}: label must be text")
    _require(action["drive"] in DRIVES, f"{name}: unknown drive {action['drive']}")
    _require(_number(action["seconds"]) and action["seconds"] > 0, f"{name}: seconds must be positive")
    for need, amount in [*action["eases"].items(), *action.get("costs", {}).items()]:
        _require(need in NEEDS, f"{name}: unknown need {need}")
        _require(_number(amount) and 0 <= amount <= 2, f"{name}: bad amount for {need}")
    for trait, tilt in action.get("suits", {}).items():
        _require(trait in TRAITS, f"{name}: unknown trait {trait}")
        _require(_number(tilt) and -1 <= tilt <= 1, f"{name}: tilt for {trait} must be -1 to 1")
    for trait, sign in action.get("shapes", {}).items():
        _require(trait in TRAITS, f"{name}: unknown trait {trait}")
        _require(type(sign) is int and sign in (1, -1), f"{name}: {trait} can only be shaped by 1 or -1")
    _check_condition(name, action.get("when", {}), state, names)
    for key in action.get("futile_while", {}):
        _require(key in facts, f"{name}: unknown fact {key}")
    _require(action["outcomes"] and not action["outcomes"][-1]["if"],
             f"{name}: the last outcome must have an empty condition")
    for outcome in action["outcomes"]:
        _check_outcome(name, outcome, state, facts, names)


def _check_outcome(name, outcome, state, facts, names):
    _require(type(outcome["succeeded"]) is bool and isinstance(outcome["notices"], str),
             f"{name}: an outcome needs succeeded and notices")
    _check_condition(name, outcome["if"], state, names)
    _check_effects(name, outcome, state, facts)


def _check_effects(name, outcome, state, facts):
    for key, change in outcome.get("changes", {}).items():
        initial = _state_value(name, key, state)
        if change is None:
            _require(initial is None, f"{name}: {key} cannot be cleared")
        elif change == "now":
            _require(initial is None, f"{name}: {key} cannot hold a time")
        elif isinstance(change, dict):
            _require(set(change) == {"add"} and type(initial) is int and type(change["add"]) is int,
                     f"{name}: cannot add to {key}")
        else:
            _require(type(change) is type(initial), f"{name}: wrong value type for {key}")
    for key, value in outcome.get("learns", {}).items():
        _require(key in facts and isinstance(value, str), f"{name}: unknown fact {key}")


def _state_value(name, key, state):
    item, _, field = key.partition(".")
    _require(field in state.get(item, {}), f"{name}: unknown state key {key}")
    return state[item][field]


def _check_condition(name, condition, state, names):
    for key, expected in condition.items():
        if key in ("night", "wet"):
            _require(type(expected) is bool, f"{name}: {key} must be true or false")
        elif key not in names:
            _state_value(name, key, state)
        if isinstance(expected, dict):
            _require(all(op in OPERATORS and _number(v) for op, v in expected.items()),
                     f"{name}: bad condition on {key}")
