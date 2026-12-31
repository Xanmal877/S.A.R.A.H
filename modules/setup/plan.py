"""`service plan`: what is there and what would change. Reads only."""
from modules.setup import env, install, service, unit
from modules.setup.system import Failed


def _environment(host) -> str:
    return "present" if host.python.exists() else "missing"


def _unit(host) -> str:
    try:
        text = unit.installed(host)
        if text is None:
            return "not installed"
        if not unit.is_sarah(text):
            return "a file that is not a S.A.R.A.H. unit"
        if not unit.is_ours(host, text):
            return f"installed for another copy, {unit.checkout_of(host, text)}"
        differs = "" if text == unit.render(host) else ", differs from the template"
        return "installed for this checkout" + differs
    except Failed as e:
        return str(e)


def _service(host) -> str:
    try:
        service.need_session(host)
    except Failed as e:
        return str(e)
    now_state = service.state(host)
    line = f"{now_state}, {service.enabled(host)}"
    if now_state not in service.RUNNING and (pids := service.manual_pids(host)):
        line += f"; running outside the service (PID {pids[0]})"
    return line


def _code(host) -> str:
    if env.git_dir(host) is None:
        return "not a git checkout, so update and back do not work here"
    branch = env.git(host, "rev-parse", "--abbrev-ref", "HEAD")
    changed = env.git(host, "status", "--porcelain", "--untracked-files=no")
    return f"{branch} at {env.head(host)[:12]}" + (", with local changes" if changed else ", clean")


def show(host) -> int:
    host.say(f"checkout: {host.checkout}")
    for name, value in (("code", _code), (".venv", _environment), ("unit", _unit), ("service", _service)):
        host.say(f"{name}: {value(host)}")
    previous = env.load(host).get("previous")
    host.say(f"back would return to: {previous['commit'][:12] if previous else 'nothing remembered'}")
    host.say("`service install` would:")
    try:
        for line in install.steps(host, install.features_wanted(host, [])):
            host.say(f"  - {line}")
    except Failed as e:
        host.say(f"  - refuse: {e}")
    host.say("Nothing was changed.")
    return 0
