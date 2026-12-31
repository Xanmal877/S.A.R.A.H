"""`service remove`: the unit only, and only if it is ours."""
from modules.setup import service, unit


def remove(host, yes) -> int:
    service.need_session(host)
    target, text = unit.path(host), unit.installed(host)
    kept = f"Her data stays in {host.sarah_home}; the checkout stays at {host.checkout}."
    if text is None:
        host.say(f"The service is not installed, so there is nothing to remove. {kept}")
        return 0
    if not unit.is_ours(host, text):
        host.say(f"{target} does not start this checkout, so it is left alone. {kept}")
        return 1
    if not host.confirmed([f"stop and disable {unit.NAME}", f"delete {target}",
                           "systemctl --user daemon-reload", f"keep {host.sarah_home} and {host.checkout}"],
                          yes):
        return 1
    host.must(["systemctl", "--user", "disable", "--now", unit.NAME], "Stopping and disabling",
              timeout=90)
    target.unlink()
    host.must(["systemctl", "--user", "daemon-reload"], "systemctl daemon-reload", timeout=90)
    host.say(f"The service is removed. {kept}")
    for old in sorted(target.parent.glob(f"{unit.NAME}.before-*")):
        host.say(f"An earlier unit is still kept: {old}")
    return 0
