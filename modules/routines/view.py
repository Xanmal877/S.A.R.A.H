"""Routines in words, for the command line, the panel and the digest."""
from modules.routines import tasks, triggers


def when_next(row: dict, now: float) -> str:
    if not row["on"]:
        return "off"
    if row["pending"]:
        return "running now" if row["pending"]["running"] else "due, waiting to run"
    trigger = row["trigger"]
    if trigger["kind"] == "event":
        return "waits for the event"
    due = triggers.next_due(trigger, row["zone"], row["since"])
    return f"next {triggers.local(due, row['zone']):%a %Y-%m-%d %H:%M}" if due else "nothing left to run"


def limits(row: dict) -> str:
    return (f"deadline {row['deadline_s'] // 60} min after it is due, run limit {row['max_runtime_s']} s, "
            f"{row['retries']} retries, {'tells you' if row['notify'] else 'no notification'}")


def run_line(run: dict) -> str:
    return (f"{run['at'][:16].replace('T', ' ')} {run['outcome']}: {run['result']} "
            f"({run['seconds']:g} s, {run['tries']} tries)")


def line(row: dict, now: float) -> str:
    return (f"#{row['id']} {row['name']} [{'on' if row['on'] else 'off'}] {triggers.describe(row['trigger'])}"
            f" ({row['zone'] or 'local time'}): {tasks.describe(row['task'])}; {when_next(row, now)}")
