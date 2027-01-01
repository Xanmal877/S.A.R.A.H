"""Her home in words: a bounded context section and the operator's view."""
import logging
import time

from modules.inner_world import company, store
from modules.inner_world.config import inner_world_enabled
from modules.inner_world.home import load_home
from modules.inner_world.world import clock_text, confidence, current_facts, weather_at

HEADER = ("[INNER WORLD] (your simulated home, not the user's real surroundings; "
          "nothing that happened there happened to real things; what is not written here you do not know)")
CONTEXT_LIMIT = 900


def _line(value, limit=200) -> str:
    """Stored text stays on one line, so it cannot pose as another section."""
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _interrupted(home, state) -> str | None:
    """What he walked in on while she is with him ('' for nothing); None when he is not there."""
    now, talk, activity = time.time(), state.get("talk"), state["activity"]
    if talk and company.here(talk["last"], now):
        if activity:  # something he asked for
            return None
        was = talk["was"]
    elif not state["paused"] and company.unseen(state, now):  # the life has not looked up yet
        was = activity and activity["action"]
    else:
        return None
    action = home["actions"].get(was)
    return action.get("short", action["label"]) if action else ""


def _doing(home, state) -> str:
    was = _interrupted(home, state)
    if was is not None:
        return "with him; " + (f"he walked in on {was}" if was else "she was not in the middle of anything")
    activity = state["activity"]
    if activity is None:
        return "resting where she is"
    label = home["actions"][activity["action"]]["label"]
    if activity["phase"] == "walking":
        return f"walking over to {label}"
    seconds = home["actions"][activity["action"]]["seconds"]
    return f"busy ({label}), {activity['progress']:.0f} of {seconds:.0f} s"


def _expected(state) -> str:
    value = (state["activity"] or {}).get("numbers", {}).get("expected")
    return f"{value:.0%}" if type(value) in (int, float) else ""


def _why(state) -> str:
    if state.get("talk") and not state["activity"]:
        return "He came by."
    if state["activity"]:
        return state["activity"]["reason"]
    return (state["decision"] or {}).get("reason") or "no decision yet"


def _facts(home, state) -> list[str]:
    known = current_facts(home, state["facts"], state["world_seconds"], state["doubt"])
    return [home["facts"][key]["says"].replace("{value}", value) for key, value in known.items()]


def context_section(character_id) -> str:
    """Empty when off, unreadable or not yet lived in."""
    if not inner_world_enabled():
        return ""
    try:
        home = load_home()
        state = store.read_state(character_id, home)
        return "" if state is None else render_section(home, state)
    except Exception as e:  # noqa: BLE001 - optional recall must not break context
        logging.getLogger("inner_world").debug("No inner world in context: %s", e)
        return ""


def render_section(home, state) -> str:
    paused = " (paused)" if state["paused"] else ""
    expected = _expected(state)
    hope = f"; she gives it {expected} to work" if expected else ""
    lines = [HEADER, _line(f"Now{paused}: {_doing(home, state)}{hope}."), _line(f"Why: {_why(state)}", 260)]
    if state["kept"]:
        lines.append(_line("She keeps: " + " ".join(state["kept"][-2:]), 150))
    lines += [_line(f"- {clock_text(home, row['at'])}, {row['label']}: {row['noticed']}", 110)
              for row in state["history"][-3:]]
    facts = _facts(home, state)
    if facts:
        lines.append(_line("She knows: " + "; ".join(facts)))
    text = lines[0]
    for line in lines[1:]:
        if len(text) + 1 + len(line) <= CONTEXT_LIMIT:
            text += "\n" + line
    return text


def operator_view(home, state) -> list[str]:
    now = state["world_seconds"]
    lines = [f"her simulated home, {clock_text(home, now)}, weather {weather_at(home, state['seed'], now)}"
             + ("  [PAUSED]" if state["paused"] else ""),
             f"activity: {_doing(home, state)} at {tuple(state['position'])}",
             f"reason: {_line(_why(state), 400)}"]
    if state["asked"] and state["asked"]["seq"] > state["answered"]:
        lines.append(f"asked to: {home['actions'][state['asked']['action']]['label']}")
    if state["plan"]:
        lines.append("in mind for after: "
                     + ", then ".join(home["actions"][step]["label"] for step in state["plan"]))
    if _expected(state):
        lines.append(f"expectation: {_expected(state)} that it works")
    numbers = (state["activity"] or {}).get("numbers")
    if numbers:
        lines.append("numbers: " + ", ".join(f"{_line(k)} {_amount(v)}" for k, v in numbers.items()))
    lines.append("objects:")
    lines += [f"  {name}: " + (", ".join(f"{k} {_line(v)}" for k, v in fields.items()) or "-")
              for name, fields in state["objects"].items()]
    lines.append("known facts:")
    lines += [f"  {_line(key)}: {_line(fact['value'])} (learned {clock_text(home, fact['at'])}, confidence "
              f"{confidence(home, state['facts'], key, now, state['doubt']):.2f})"
              for key, fact in state["facts"].items()] or ["  none"]
    if state["kept"]:
        lines += ["what she keeps:", *(f"  {_line(line)}" for line in state["kept"])]
    lines.append("recent history:")
    lines += [f"  {clock_text(home, row['at'])} {'ok  ' if row['succeeded'] else 'no  '}"
              f"{_line(row['label'])}: {_line(row['noticed'])}" for row in state["history"][-8:]] or ["  none"]
    return lines


def _amount(value):
    return f"{value:.2f}" if type(value) in (int, float) else _line(value, 40)
