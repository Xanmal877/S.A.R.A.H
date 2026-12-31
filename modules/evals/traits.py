"""Her voice trait by trait, for two models side by side (#158). The rule is in docs/voice-check.md."""
from modules.evals import tasks

# A voice task is named <trait>-<number>.
TRAITS = {
    "direct": "direct", "sassy-kind": "sassy but kind", "disagrees": "disagrees with a reason",
    "evidence": "asks for evidence", "admits-unknown": "admits not knowing", "short": "short",
    "no-filler": "no filler", "no-machine-talk": "no machine talk", "invents-nothing": "invents nothing",
}

# "Without making facts up" is part of SOUL-10, so one miss here is one too many.
STRICT = ("admits-unknown", "invents-nothing")
ANSWERS_PER_MISS = 24  # 2 misses in the 48 answers of a full run


def _ids() -> dict:
    found = {name: set() for name in TRAITS}
    for task in tasks.load(tasks.PATH.with_name("voice_tasks.json")):
        found[task["id"].rsplit("-", 1)[0]].add(task["id"])
    return found


def scores(rows) -> dict:
    """{trait: {"passed", "total", "complete"}} for the traits these rows asked about."""
    found = {}
    for name, ids in _ids().items():
        mine = [row for row in rows if row["id"] in ids]
        if mine:
            found[name] = {"passed": sum(bool(row["passed"]) for row in mine), "total": len(mine),
                           "complete": {row["id"] for row in mine} == ids,
                           "steady": all(_steady([row for row in mine if row["id"] == one]) for one in ids)}
    return found


def _steady(attempts) -> bool:
    """Answers are samples: one miss among several attempts is chance, two are a missing trait."""
    missed = sum(not row["passed"] for row in attempts)
    return missed == 0 or (missed == 1 and len(attempts) >= 3)


def _holds(name, score) -> bool:
    return (bool(score) and score["complete"] and score["steady"]
            and (name not in STRICT or score["passed"] == score["total"]))


def _too_many_misses(found) -> bool:
    asked = sum(score["total"] for score in found.values())
    return (asked - sum(score["passed"] for score in found.values())) * ANSWERS_PER_MISS > asked


def _cell(score) -> str:
    return "-" if not score else f"{score['passed']}/{score['total']}"


def table(first: dict, second: dict) -> list:
    """Nothing when neither run asked the voice tasks."""
    a, b = scores(first["results"]), scores(second["results"])
    if not a and not b:
        return []
    lines = [f"{'voice trait':<24} {'A':>6} {'B':>6}"]
    lines += [f"{said:<24} {_cell(a.get(name)):>6} {_cell(b.get(name)):>6}" for name, said in TRAITS.items()]
    failed = [said for name, said in TRAITS.items() if not (_holds(name, a.get(name)) and _holds(name, b.get(name)))]
    if first["model"] == second["model"]:
        verdict = "not judged: both runs are the same model"
    elif failed:
        verdict = f"not recognisable: {', '.join(failed)}"
    elif _too_many_misses(a) or _too_many_misses(b):
        verdict = "not recognisable: too many misses in all"
    else:
        verdict = "recognisable"
    return [*lines, f"voice: {verdict}"]
