"""`service install`: environment, requirements, unit, and waiting until she is up."""
from datetime import datetime, timezone

from modules.setup import env, service, unit
from modules.setup.system import Failed


def features_wanted(host, asked) -> list:
    have = set(env.load(host).get("features", [])) | set(asked)
    return [name for name in env.FEATURES if name in have]


def _unit_step(host, old, new) -> list:
    target = unit.path(host)
    if old is None:
        return [f"write {target} for {host.checkout}"]
    if old == new:
        return [f"keep {target}, it is already right"]
    return [f"replace {target}, keeping the present one as {unit.NAME}.before-<time>:",
            *(f"    {line}" for line in unit.difference(old, new))]


def steps(host, features) -> list:
    old, new = unit.installed(host), unit.render(host)
    if old is not None and not unit.is_sarah(old):
        raise Failed(f"{unit.path(host)} is not a S.A.R.A.H. unit, so it is left alone. "
                     "Move it away yourself if it should be replaced.")
    plan = [] if host.python.exists() else [f"create {host.checkout / '.venv'}"]
    plan.append("pip install -r " + " -r ".join(env.install_source(host, name) for name in env.requirement_files(features)))
    plan += _unit_step(host, old, new)
    plan.append("systemctl --user daemon-reload, enable and (re)start the service")
    plan.append(f"wait up to {service.WAIT_S} s for her heartbeat, then show the doctor's problems; "
                "if she does not come up, stop and disable the service again")
    return plan


def install(host, asked, yes) -> int:
    service.need_session(host)
    service.need_no_manual_daemon(host)
    features = features_wanted(host, asked)
    if not host.confirmed(steps(host, features), yes):
        return 1
    env.ensure(host)
    env.install_requirements(host, features)
    env.save(host, {**env.load(host), "features": features})
    kept = unit.write(host, unit.render(host), f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}")
    if kept:
        host.say(f"The unit that was there is kept as {kept}")
    _bring_up(host)
    host.say("She is installed and running.")
    if "browser" in features:
        host.say("For the browser's Firefox, run once: .venv/bin/python -m playwright install firefox")
    service.report_problems(host)
    return 0


def _bring_up(host) -> None:
    try:
        host.must(["systemctl", "--user", "daemon-reload"], "systemctl daemon-reload", timeout=90)
        host.must(["systemctl", "--user", "enable", unit.NAME], "Enabling the service", timeout=90)
        service.start(host)
    except Failed as e:
        code = service.systemctl(host, "disable", "--now", unit.NAME)[0]
        after = ("The service was stopped and disabled again." if not code else
                 f"Stopping it again also failed; run: systemctl --user disable --now {unit.NAME}")
        raise Failed(f"{e}\n{after}") from None
