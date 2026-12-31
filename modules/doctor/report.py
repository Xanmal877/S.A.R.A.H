"""Runs every check and writes the result: problems first, grouped, with a count line."""
from modules.doctor import files, reach, running, setup
from modules.doctor.finding import LEVELS, Env, Finding, warning

GROUPS = (
    ("Set-up", setup.CHECKS),
    ("Stored data", files.CHECKS),
    ("Running", running.CHECKS),
    ("Network and model", (running.open_sockets, reach.hive, reach.model_route, reach.live_model)),
    ("This machine", (reach.clock, reach.screen, reach.code_version)),
)


def _checked(check, env) -> list:
    try:
        found = check(env)
    except Exception as e:  # noqa: BLE001 - one broken check must not hide the others
        name = check.__name__.replace("_", " ")
        return [warning(f"The {name} check could not check: {type(e).__name__}.")]
    return [found] if isinstance(found, Finding) else found


def _rank(finding) -> int:
    return LEVELS.index(finding.level)


def run(env=None) -> list:
    """[(group, findings)], the worst first at both levels."""
    env = env or Env()
    groups = [(name, sorted((f for check in checks for f in _checked(check, env)), key=_rank))
              for name, checks in GROUPS]
    return sorted(groups, key=lambda group: min(map(_rank, group[1]), default=len(LEVELS)))


def counts(groups) -> dict:
    levels = [finding.level for _, findings in groups for finding in findings]
    return {level: levels.count(level) for level in LEVELS}


def exit_code(groups) -> int:
    return 1 if counts(groups)["problem"] else 0


def render(groups) -> str:
    lines = []
    for name, findings in groups:
        lines.append(f"{name}:")
        for finding in findings:
            lines.append(f"  {finding.level}: {finding.text}")
            if finding.fix:
                lines.append(f"    fix: {finding.fix}")
    total = counts(groups)
    lines.append(f"{total['problem']} problems, {total['warning']} warnings, "
                 f"{total['note']} notes, {total['ok']} ok")
    return "\n".join(lines)


def as_data(groups) -> dict:
    return {"groups": [{"name": name, "findings": [finding._asdict() for finding in findings]}
                       for name, findings in groups], "counts": counts(groups)}
