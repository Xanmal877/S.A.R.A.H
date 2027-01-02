"""Both measurements of what a model still does (#197), in one throwaway root, as one table."""
import math
import statistics

from modules.evals import heard, said
from modules.evals.meter import Meter
from modules.evals.sandbox import fake_tools, isolated, require_throwaway

PARTS = {"ears": heard, "voice": said}
GROUPS = ("ears", "traps", "voice")
HEAD = ("right", "wrong", "refused", "retries", "fallback", "median ms", "95% ms", "tokens in", "tokens out")


class Scripted:
    """The dry run's client: every task answered as a perfect model would."""
    def __init__(self):
        self.reply = ""

    async def generate_response(self, prompt: str) -> str:
        return self.reply


async def evaluate(client, root, repeat: int = 1, only=tuple(PARTS), chosen=None) -> dict:
    root = require_throwaway(root)
    meter, rows = Meter(client), []
    with isolated(root), fake_tools({}):
        for attempt in range(1, repeat + 1):
            for name in only:
                for task in (chosen or {}).get(name) or PARTS[name].load():
                    if isinstance(client, Scripted):
                        client.reply = heard.ideal(task) if name == "ears" else task["ideal"]
                    rows.append({**await PARTS[name].run(task, meter), "attempt": attempt})
    return {"results": rows}


def _sum(rows, key):
    found = [row[key] for row in rows if row[key] is not None]
    return sum(found) if found else None


def totals(rows) -> tuple:
    """The nine columns of HEAD for these rows."""
    ms = sorted(row["ms"] for row in rows)
    return (sum(row["passed"] for row in rows), sum(not row["passed"] for row in rows),
            sum(row["refused"] for row in rows), sum(row["retries"] for row in rows),
            sum(row["fallback"] for row in rows), round(statistics.median(ms)) if ms else None,
            ms[math.ceil(0.95 * len(ms)) - 1] if ms else None, _sum(rows, "in"), _sum(rows, "out"))


def _by_group(run: dict) -> dict:
    groups = {name: [row for row in run["results"] if row["group"] == name] for name in GROUPS}
    return {**{name: rows for name, rows in groups.items() if rows}, "all": run["results"]}


def _line(first: str, values) -> str:
    return f"{first:<10}" + "".join(f"{'-' if value is None else value:>11}" for value in values)


def render(run: dict, safe) -> str:
    lines = [f"model: {safe(run['model'])} ({safe(run['api_type'])}), repeat {run['repeat']}", _line("", HEAD)]
    lines += [_line(name, totals(rows)) for name, rows in _by_group(run).items()]
    for row in run["results"]:
        if not row["passed"]:
            lines.append(f"MISS {row['id']} #{row['attempt']}: {safe('; '.join(row['misses']))}")
            lines.append(f"     reply: {safe(row['reply'])}")
    return "\n".join(lines)


def compare(first: dict, second: dict, safe) -> str:
    """Two saved runs side by side, and the tasks they differ on."""
    lines = [f"A: {safe(first['model'])} ({safe(first['api_type'])})",
             f"B: {safe(second['model'])} ({safe(second['api_type'])})"]
    a, b = _by_group(first), _by_group(second)
    for name in (name for name in a if name in b):
        lines += [_line("", HEAD), _line(f"{name} A", totals(a[name])), _line(f"{name} B", totals(b[name]))]
    passed = [{}, {}]
    for found, run in zip(passed, (first, second)):
        for row in run["results"]:
            found[row["id"]] = found.get(row["id"], 0) + row["passed"]
    lines += [f"differs: {task} A {passed[0][task]}, B {passed[1][task]}"
              for task in passed[0] if task in passed[1] and passed[0][task] != passed[1][task]]
    return "\n".join(lines)
