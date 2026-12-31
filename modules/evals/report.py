"""The evaluation in words, for one model or two side by side."""
from modules.evals import traits


def _safe(text) -> str:
    """Model text on one line, with control characters spelled out."""
    return "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in " ".join(str(text).split()))


def _seconds(value) -> str:
    return "unknown" if value is None else f"{value:.2f} s"


def render(report: dict) -> str:
    lines = [f"model: {_safe(report['model'])} ({_safe(report['api_type'])}), repeat {report['repeat']}"]
    lines += [f"  {name:<18} {group['passed']}/{group['total']}" for name, group in report["groups"].items()]
    lines.append(f"passed {report['passed']}/{report['total']}; median {_seconds(report['median_s'])}, "
                 f"slowest {_seconds(report['slowest_s'])}; tokens "
                 f"{'unknown' if report['tokens'] is None else report['tokens']}")
    for row in report["results"]:
        if not row["passed"]:
            lines.append(f"MISS {row['id']} #{row['attempt']}: {_safe('; '.join(row['misses']))}")
            lines.append(f"     reply: {_safe(row['reply'])}")
    return "\n".join(lines)


def _rate(group) -> str:
    return "-" if group is None else f"{group['passed']}/{group['total']}"


def _by_task(report) -> dict:
    found = {}
    for row in report["results"]:
        passed, total = found.get(row["id"], (0, 0))
        found[row["id"]] = (passed + row["passed"], total + 1)
    return found


def compare(first: dict, second: dict) -> str:
    lines = [f"A: {_safe(first['model'])} ({_safe(first['api_type'])})",
             f"B: {_safe(second['model'])} ({_safe(second['api_type'])})",
             f"{'group':<18} {'A':>8} {'B':>8}"]
    for name in dict.fromkeys([*first["groups"], *second["groups"]]):
        lines.append(f"{name:<18} {_rate(first['groups'].get(name)):>8} {_rate(second['groups'].get(name)):>8}")
    lines.append(f"{'passed':<18} {_rate(first):>8} {_rate(second):>8}")
    for label, key in (("median", "median_s"), ("slowest", "slowest_s")):
        lines.append(f"{label:<18} {_seconds(first[key]):>8} {_seconds(second[key]):>8}")
    tokens = ["unknown" if r["tokens"] is None else str(r["tokens"]) for r in (first, second)]
    lines.append(f"{'tokens':<18} {tokens[0]:>8} {tokens[1]:>8}")
    a, b = _by_task(first), _by_task(second)
    for task in (name for name in a if name in b):
        if a[task][0] * b[task][1] != b[task][0] * a[task][1]:
            lines.append(f"differs: {task} A {a[task][0]}/{a[task][1]}, B {b[task][0]}/{b[task][1]}")
    return "\n".join([*lines, *traits.table(first, second)])
