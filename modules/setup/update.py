"""`service update` and `service back`: one commit forward by fast-forward, one step back.

The record's `pending` is written before anything changes and cleared at the end, so a run that was
interrupted is finished by running the command again."""
from datetime import datetime, timezone

from modules.setup import env, service, unit
from modules.setup.system import Failed

NOT_RUNNING = "She was not running before, so she is not started."


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _checks(host) -> dict:
    """Refusals that need no change and no network; returns the record."""
    service.need_session(host)
    if env.git_dir(host) is None:
        raise Failed("This copy is not a git checkout, so it cannot be updated or taken back.")
    if env.git(host, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD":
        raise Failed("No branch is checked out (detached HEAD). Switch to a branch first.")
    if changed := env.git(host, "status", "--porcelain", "--untracked-files=no"):
        raise Failed(f"The checkout has local changes, so nothing is done:\n{changed}\n"
                     "Commit or stash them first.")
    service.need_no_manual_daemon(host)
    return env.load(host)


def _freeze(host) -> str:
    if not host.python.exists():
        return ""
    env.ensure(host)  # a .venv made by uv has no pip yet
    return env.pip(host, "freeze", what="pip freeze", timeout=120)


def _upstream(host) -> str:
    code, output = host.run(["git", "-C", host.checkout, "rev-parse", "--abbrev-ref", "@{u}"])
    if code:
        raise Failed("This branch follows no remote branch, so there is nothing to update from.")
    return output.strip()


def _was_running(host, pending) -> bool:
    if pending:
        return pending["was_running"]
    return service.state(host) in service.RUNNING


def _changed_requirements(host, record, old, new) -> list:
    names = env.requirement_files(record.get("features", []))
    names += [env.lock_of(name) for name in names]
    return env.git(host, "diff", "--name-only", old, new, "--", *names).split()


def _stop_if_running(host) -> None:
    if service.state(host) in service.RUNNING:
        service.stop(host)


def _restore_packages(host, record, freeze) -> None:
    """The exact versions remembered before; the requirement files if that cannot be done."""
    env.ensure(host)
    if freeze.strip():
        saved = env.git_dir(host) / "sarah-service-freeze.txt"
        saved.write_text(freeze, encoding="utf-8")
        try:
            env.pip(host, "install", "-r", saved, what="Restoring the earlier packages")
            return
        except Failed as e:
            host.say(f"{e}\nInstalling the requirement files instead.")
    env.install_requirements(host, record.get("features", []))


def _state_written_since(host, moment) -> bool:
    since = datetime.fromisoformat(moment).timestamp()
    return any(path.is_file() and path.stat().st_mtime >= since
               for path in (host.sarah_home / "state").rglob("*"))


def _data_notice(host, commit, moment) -> list:
    """Says whether the newer version has written her data; nothing is ever restored here."""
    if not moment or not _state_written_since(host, moment):
        return []
    stamp = f"{datetime.fromisoformat(moment):%Y%m%dT%H%M%SZ}"
    made = sorted(path for path in (host.sarah_home / "backups").glob("*-before-upgrade")
                  if path.name >= stamp)
    backup = (f"The backup made before the upgrade is {made[0]}" if made else
              "No backup from before the upgrade was found")
    return [f"note: her stored data was already written by the newer version ({commit[:12]}). "
            f"{backup}; nothing is restored automatically (sarah_ctl.py restore does that)."]


def _move_back(host, record, commit, newer) -> list:
    """Returns the requirement files that differ."""
    changed = _changed_requirements(host, record, commit, newer)
    env.git(host, "reset", "--keep", commit)
    return changed


def _refresh_unit_hint(host) -> None:
    text = unit.installed(host)
    if text is not None and unit.is_ours(host, text) and text != unit.render(host):
        host.say("The installed unit differs from this version's: sarah_ctl.py service install")


def _roll_back(host, record, reason) -> int:
    pending = record["pending"]
    host.say(f"The update failed: {reason}\nGoing back to {pending['from'][:12]}.")
    _stop_if_running(host)
    newer = env.head(host)
    if _move_back(host, record, pending["from"], newer):
        _restore_packages(host, record, pending["freeze"])
    for line in _data_notice(host, newer, pending["started"]):
        host.say(line)
    if pending["was_running"]:
        try:
            service.start(host)
        except Failed as e:
            service.stop(host)
            raise Failed(f"The earlier version did not come up either, so the service is stopped.\n{e}")
        host.say("The earlier version is running again.")
    env.save(host, {**record, "pending": None})
    return 1


def _update_plan(host, record, upstream) -> list:
    pending = record.get("pending")
    plan = ["finish the run that was interrupted"] if pending else []
    plan.append(f"fetch, then fast-forward {env.head(host)[:12]} from {upstream}")
    plan.append("install requirements only if their files changed")
    if _was_running(host, pending):
        plan.append(f"stop her, and start her again (up to {service.WAIT_S} s for the heartbeat)")
        plan.append("if that fails, go back to the present commit and start that")
    else:
        plan.append("leave her stopped, as she is not running now")
    return plan


def _fetch(host, pending) -> bool:
    """True when there is something to do."""
    env.git(host, "fetch", "--quiet", timeout=300)
    head, newest = env.head(host), env.git(host, "rev-parse", "@{u}")
    if host.run(["git", "-C", host.checkout, "merge-base", "--is-ancestor", head, newest])[0]:
        raise Failed("The branch cannot fast-forward: it has commits its upstream does not have. "
                     "Nothing was changed.")
    return bool(pending) or head != newest


def update(host, yes) -> int:
    record = _checks(host)
    upstream = _upstream(host)
    if not host.confirmed(_update_plan(host, record, upstream), yes):
        return 1
    earlier = record.get("pending")
    if not _fetch(host, earlier):
        host.say("Already up to date; nothing was changed.")
        return 0
    resume = earlier if earlier and earlier["step"] == "update" else None
    record["pending"] = resume or {
        "step": "update", "from": env.head(host), "freeze": _freeze(host), "started": None,
        "was_running": _was_running(host, earlier)}
    env.save(host, record)
    _stop_if_running(host)
    # Only now: what she wrote while shutting down is not the newer version's.
    record["pending"]["started"] = record["pending"]["started"] or _utc_now()
    env.save(host, record)
    try:
        _apply(host, record)
    except Failed as e:
        return _roll_back(host, record, e)
    return _finish_update(host, record)


def _apply(host, record) -> None:
    pending = record["pending"]
    env.git(host, "merge", "--ff-only", "--quiet", "@{u}")
    if _changed_requirements(host, record, pending["from"], "HEAD") or not host.python.exists():
        env.ensure(host)
        env.install_requirements(host, record.get("features", []))
    if pending["was_running"]:
        service.start(host)


def _finish_update(host, record) -> int:
    pending, now = record["pending"], env.head(host)
    previous = record.get("previous")
    if now != pending["from"]:
        previous = {"commit": pending["from"], "to": now, "freeze": pending["freeze"],
                    "updated": pending["started"]}
    env.save(host, {**record, "previous": previous, "pending": None})
    host.say(f"Updated {pending['from'][:12]} -> {now[:12]}. To undo: sarah_ctl.py service back")
    host.say("She is running." if pending["was_running"] else NOT_RUNNING)
    _refresh_unit_hint(host)
    if pending["was_running"]:
        service.report_problems(host)
    return 0


def _target(host, record) -> dict:
    """Where `back` goes: out of an unfinished run, or one step behind the last update."""
    pending, previous = record.get("pending"), record.get("previous")
    if pending and pending["step"] == "back":
        return pending
    if pending:
        source = {"commit": pending["from"], "freeze": pending["freeze"], "updated": pending["started"]}
    elif previous:
        if env.head(host) != previous["to"]:
            raise Failed("The checkout has moved since the last update, so there is no step to undo.")
        source = previous
    else:
        raise Failed("There is nothing to go back to: no update is remembered.")
    return {"step": "back", "from": env.head(host), "to": source["commit"],
            "freeze": source["freeze"], "updated": source["updated"],
            "was_running": _was_running(host, pending)}


def back(host, yes) -> int:
    record = _checks(host)
    target = _target(host, record)
    plan = [f"go back from {target['from'][:12]} to {target['to'][:12]}",
            "restore the earlier packages if the requirement files differ",
            (f"stop her, and start the earlier version (up to {service.WAIT_S} s for the heartbeat)"
             if target["was_running"] else "leave her stopped, as she is not running now"),
            *_data_notice(host, target["from"], target["updated"])]
    if not host.confirmed(plan, yes):
        return 1
    record["pending"] = target
    env.save(host, record)
    _stop_if_running(host)
    if _move_back(host, record, target["to"], target["from"]):
        _restore_packages(host, record, target["freeze"])
    if target["was_running"]:
        try:
            service.start(host)
        except Failed as e:
            service.stop(host)
            raise Failed(f"The earlier version did not come up, so the service is stopped.\n{e}\n"
                         "To go forward again: sarah_ctl.py service update")
    env.save(host, {**record, "previous": None, "pending": None})
    host.say(f"She is back at {target['to'][:12]}.")
    if not target["was_running"]:
        host.say(NOT_RUNNING)
    return 0
