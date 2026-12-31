"""The filed action, the other ways to the same end and leaving it, played on copies of a model of
the target built from reads only (#161). What is kept holds counts, never a name."""
import asyncio
import copy
import math

from modules import operator_stop
from modules.memory import local_mark
from modules.soul.experience import lessons, postconditions
from modules.system.packages import pkg_manager

MODEL_SECONDS = 3.0  # with the look before it, 5 seconds in all
MOST = 40
LEAVE = ""
# What stops or restarts with a unit, and what starting a unit starts too.
DOWN = ("RequiredBy", "RequisiteOf", "BoundBy", "ConsistsOf")
ALONG = ("Requires", "BindsTo", "Wants")
_SHOWN = ",".join(("Id", "LoadState", "ActiveState", "InactiveExitTimestampMonotonic",
                   "ActiveEnterTimestampMonotonic", *DOWN, *ALONG))
_LINKS = "{{.Id}}\t{{.Name}}\t{{.HostConfig.NetworkMode}}\t{{json .HostConfig.Links}}"
_UP = {"active": True, "reloading": True, "inactive": False, "failed": False}
# family -> (one, several) of what goes, then of what comes
_OTHERS = {
    "service": (("unit goes down with it", "units go down with it"),
                ("unit is started with it", "units are started with it")),
    "container": (("container that uses it loses it", "containers that use it lose it"),
                  ("container is started with it", "containers are started with it")),
    "package": (("package is removed with it", "packages are removed with it"),
                ("package comes with it", "packages come with it"))}


def options(tool) -> list:
    """The filed one first, then the other ways to the same end, then leaving it."""
    mine = postconditions.TABLE.get(tool)
    if not mine:
        return []
    others = [other for other, row in postconditions.TABLE.items()
              if other != tool and (row.argv, row.expected) == (mine.argv, mine.expected)]
    return [tool, *others][:3] + [LEAVE]


def _family(tool) -> str:
    return tool.rsplit("_", 1)[-1]


def _model(targets) -> dict:
    """up: name -> True, False or None. down/along: name -> others, None where unread."""
    return {"up": dict(targets), "down": {}, "along": {}, "refused": False, "took": None}


def _took(unit):
    try:
        micro = int(unit["ActiveEnterTimestampMonotonic"]) - int(unit["InactiveExitTimestampMonotonic"])
    except (KeyError, ValueError):
        return None
    return max(1, math.ceil(micro / 1e6)) if 0 <= micro <= 600e6 else None


async def _show(names, run) -> dict:
    code, out, _ = await run(["systemctl", "show", f"--property={_SHOWN}", "--no-pager", "--", *names])
    blocks = [dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
              for block in out.strip().split("\n\n")]
    return dict(zip(names, blocks)) if code == 0 and len(blocks) == len(names) else {}


async def _walk(model, edge, wanted, run):
    """Follow one kind of dependency from the targets that are `wanted` (up or down)."""
    keys = DOWN if edge == "down" else ALONG
    frontier = [name for name, up in model["up"].items() if up is wanted]
    seen = set(frontier)
    while frontier:
        found = await _show(frontier, run)
        if not found:
            return
        following = []
        for name, unit in found.items():
            model["up"].setdefault(name, _UP.get(unit.get("ActiveState")))
            if model["took"] is None:
                model["took"] = _took(unit)
            if model["up"][name] is not wanted:
                continue
            model[edge][name] = [other for key in keys for other in unit.get(key, "").split()]
            following += [other for other in model[edge][name] if other not in seen]
            seen.update(model[edge][name])
        if len(seen) > MOST:
            model[edge].clear()
            return
        frontier = list(dict.fromkeys(following))


async def _units(model, run):
    for edge, wanted in (("down", True), ("along", False)):
        await _walk(model, edge, wanted, run)


async def _containers(model, run):
    """Running containers that share a target's network or are linked to it."""
    binary = (postconditions._container_argv("x") or [None])[0]
    running = [name for name, up in model["up"].items() if up]
    if not binary or not running:
        return
    code, out, _ = await run([binary, "ps", "-q", "--no-trunc"])
    ids = out.split()
    if code != 0 or len(ids) > MOST:
        return
    code, out, _ = await run([binary, "inspect", "--type", "container", "--format", _LINKS, "--", *ids])
    rows = [line.split("\t") for line in out.splitlines()]
    if code != 0 or any(len(row) != 4 for row in rows):
        return
    for target in running:
        own = [row for row in rows if row[1].lstrip("/") == target
               or (len(target) >= 12 and row[0].startswith(target))]
        names = {target, *(row[0] for row in own), *(row[1].lstrip("/") for row in own)}
        model["down"][target] = [
            row[1].lstrip("/") for row in rows if row[2].removeprefix("container:") in names
            or any(f'"/{name}:' in row[3] for name in names)]
        for other in model["down"][target]:
            model["up"].setdefault(other, True)
            model["down"].setdefault(other, [])


async def _packages(model, run):
    missing = [name for name, up in model["up"].items() if up is False]
    present = [name for name, up in model["up"].items() if up]
    plans = (("along", missing, ["-Sp"]), ("down", present, ["-Rs", "--print"]))
    for edge, names, flags in plans:
        if not names:
            continue
        code, out, err = await run([pkg_manager.mgr, *flags, "--print-format", "%n", "--", *names])
        if edge == "down" and "could not satisfy dependencies" in out + err:
            model["refused"] = True
        if code != 0:
            continue
        others = [name for name in out.split() if name not in names]
        for name in names:
            model[edge][name] = others if name == names[0] else []
        for other in others:
            model["up"].setdefault(other, edge == "down")
            model[edge].setdefault(other, [])


_READERS = {"service": _units, "container": _containers, "package": _packages}


def _reach(model, edge, start):
    """(the targets and all they lead to, whether every step on the way was read)."""
    found, frontier, complete = set(start), list(start), True
    while frontier:
        name = frontier.pop()
        if name not in model[edge]:
            complete = False
            continue
        wanted = edge == "down"
        for other in model[edge][name]:
            if other not in found and model["up"].get(other) is wanted:
                found.add(other)
                frontier.append(other)
    return found, complete


def play(model, tool, targets) -> dict:
    """What follows if `tool` is used, worked out on a copy: the model itself stays as read."""
    world, family = copy.deepcopy(model), _family(tool)
    found = {"tool": tool, "changes": False, "others": 0, "comes": 0, "refused": False, "away": None}
    if tool == LEAVE:
        return found
    if any(model["up"][name] is None for name in targets):
        return {**found, "changes": None, "others": None, "comes": None}
    wanted, again = postconditions.TABLE[tool].expected, tool.startswith("restart_")
    moved = [name for name in targets if world["up"][name] is not wanted or again]
    if not moved:
        return found
    if not wanted and model["refused"]:
        return {**found, "changes": True, "refused": True}
    if again or not wanted:  # what goes down with the running ones; a restart brings it back
        gone, complete = _reach(world, "down", [name for name in moved if world["up"][name]])
        found["others"] = len(gone - set(targets)) if complete else None
        world["up"].update(dict.fromkeys(gone, False))
    if wanted and family != "container":
        come, complete = _reach(world, "along", [name for name in moved if model["up"][name] is False])
        found["comes"] = len(come - set(targets)) if complete else None
    world["up"].update(dict.fromkeys(targets, wanted))
    away = model["took"] if again and family == "service" and len(targets) == 1 else None
    return {**found, "changes": True, "away": away}


async def compare(tool, args, states, seconds=MODEL_SECONDS, run=None) -> list:
    """Every option played on the one model; empty when the action cannot be modelled."""
    names = postconditions.names_of(tool, args)
    if not names or len(states) != len(names) or operator_stop.is_stopped():
        return []
    model = _model(zip(names, states))
    try:
        async with asyncio.timeout(seconds):
            await _READERS[_family(tool)](model, run or postconditions._run)
    except Exception:  # noqa: BLE001 - what could not be read stays unread
        pass
    return [{**play(model, option, names), "up": all(states)} for option in options(tool)]


def weigh(character_id, args, tool, rows) -> None:
    """Add how often each option's tool worked on this target."""
    from modules.soul.action_proposals import rehearsal

    records = local_mark.visible(lessons.peek(character_id)["subjects"])
    subject = rehearsal._subject(tool, args)
    for row in rows:
        if row["tool"]:
            row["worked"], row["checked"] = rehearsal._record(records, row["tool"], subject)


def predictions(proposals) -> dict:
    """{tool: (right, checked)}: was the end state predicted for the filed action what the check found?"""
    found = {}
    for entry in proposals:
        try:
            filed = entry["rehearsal"]["compared"][0]
            checked = entry.get("verification")
            if checked not in postconditions.VERDICTS or filed["changes"] is None:
                continue
            right = (checked == postconditions.CONFIRMED) is not filed["refused"]
        except (KeyError, TypeError, IndexError):
            continue
        was_right, of = found.get(entry["tool"], (0, 0))
        found[entry["tool"]] = (was_right + right, of + 1)
    return found


def predicted(found) -> str:
    return f"predictions right {found[0]} of {found[1]}" if found else ""


def _others(count, words, unread) -> list:
    if count is None:
        return [f"not sure what else {unread}"]
    return [f"{count} {words[count > 1]}"] if count else []


def _line(row, filed) -> str:
    from modules.soul.action_proposals import rehearsal

    tool = row["tool"]
    if tool == LEAVE:
        return "leave it: stays as it is"
    label, words = tool.split("_")[0], rehearsal.WORDS[tool]
    expected = postconditions.TABLE[tool].expected
    wanted = words[0 if expected else 1]
    if row["changes"] is None:
        return f"{label}: not sure, how it is now could not be read"
    if row["refused"]:
        return f"{label}: would be refused, others need it"
    if not row["changes"]:
        return f"{label}: changes nothing, it is {wanted}"
    again = tool.startswith("restart_")
    parts = [f"{wanted} again" if again and row["up"] else wanted]
    goes, comes = _OTHERS[_family(filed)]
    if again or not expected:
        parts += _others(row["others"], goes, "goes down")
    if expected:
        parts += _others(row["comes"], comes, "comes with it")
    if tool == "install_package":
        parts.append("not sure what it would replace")
    if again and row["up"]:
        parts.append(f"away about {row['away']} s" if row["away"] else "not sure how long it is away")
    checked = row.get("checked")
    parts.append(f"worked {row['worked']} of {checked}" if checked else "not sure it works, never checked here")
    return f"{label}: {', '.join(parts)}"


def lines(found) -> list:
    """Two or three plain lines; none for a proposal without a comparison, or a damaged one."""
    try:
        rows = found["compared"]
        return [_line(row, rows[0]["tool"]) for row in rows]
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return []
