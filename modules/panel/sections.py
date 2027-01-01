"""The inbox, the day, usage, quiet time, opinions, lessons, bodies, backups and shared folders: one reader each."""
from datetime import date, datetime
import time
import hashlib
import json

from modules import auto_backup, digest, quiet_hours, recovery, usage
from modules.bodies import view as body_view
from modules.files import changes, hands, shared
from modules.inbox import store as inbox_store
from modules.inbox import view as inbox_view
from modules.llmClient import LLMClient
from modules.panel.shape import action, item
from modules.panel.words import date_word, stamps, when
from modules.routines import store as routine_store, view as routine_view
from modules.soul.experience import lessons
from modules.soul.identity_state import notes as identity_notes
from modules.soul.identity_state import opinions as opinion_rules
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, get_identity_state, of_someone_else
from modules.soul.person_profiles import changes as change_log
from modules.soul.person_profiles import get_person_profile_store
from modules.soul.person_profiles import waiting as profile_waiting
from modules.workers import config as workers_config, store as worker_store, view as worker_view

FOCUS_HOURS = (1, 2, 4)
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _inbox_item(row, today) -> dict:
    hers = row["source"] == "chat"  # a model wrote down what was said to it
    due, tag = row["due"], ""
    if due and due <= today:
        tag = "Overdue" if due < today else "Due today"
    return item(f"inbox-{row['id']}", row["text"], hers=hers, tag=tag,
                fields=[("Next step", row["next_step"], hers)],
                facts=[("Kind", row["kind"]), ("Due", due and date_word(due)),
                       ("Priority", row["priority"] if row["priority"] != "normal" else ""),
                       ("Project", row["project"])],
                actions=[action("Done", "inbox.done", id=str(row["id"]), revision=str(row.get("revision", 0)))])


def bodies(ctl, character) -> dict:
    return {"items": [item(body.body_id, body.kind.capitalize(), look="compact",
                           fields=[("", f"{body_view.state(body).capitalize()}. It can {body.can}.", False)])
                      for body in body_view.of(character)]}


def inbox(ctl, character) -> dict:
    rows = inbox_store.read(character)["people"].get(inbox_store.OPERATOR, {}).get("items", [])
    today = date.today().isoformat()
    return {"items": [_inbox_item(row, today) for row in inbox_view.ordered(rows, today)],
            "add": {"do": "inbox.add", "label": "Add to inbox", "field": "New task"}}


def today(ctl, character) -> dict:
    lines = digest.build(character, ctl._shift_history).splitlines()[1:]
    counts = [line.partition(": ")[::2] for line in lines if not line.startswith(" ")]
    facts = [(name.capitalize(), count) for name, count in counts]
    return {"items": [item("today", "Counts since midnight", facts=facts)],
            "note": "The lines behind these numbers: sarah_ctl.py digest"}


def _spent_today() -> list:
    rows = usage.read()["days"].get(date.today().isoformat(), {}).values()
    total = {field: sum(row[field] for row in rows) for field in usage.FIELDS}
    tokens_in = total["input_tokens"] or total["estimated_input_tokens"]
    guess = "" if total["input_tokens"] or not tokens_in else " (estimated)"
    return [("Requests", f"{total['requests']:,}"), ("Tokens in", f"{tokens_in:,}{guess}"),
            ("Tokens out", f"{total['output_tokens']:,}")]


def _pauses() -> list:
    data = usage.read()
    ends = [usage.paused_until(data, route) for route in data["pauses"]]
    return [("", f"Her own thinking is paused until {when(datetime.fromtimestamp(end).isoformat())}: "
             "the provider said a usage limit was reached.", False) for end in ends if end]


def requests(ctl, character) -> dict:
    fields = _pauses()
    if refused := usage.held(LLMClient.from_node_config()):
        if refused != usage.PAUSED:
            fields.append(("", recovery.say(recovery.NAMED[refused]), False))
    limits = usage.limit_line()
    fields.append(("", limits[0].upper() + limits[1:] + ".", False))
    return {"items": [item("usage", "Model use today", fields=fields, facts=_spent_today())],
            "note": "Limits are set with: sarah_ctl.py usage limit"}


def _period(period) -> str:
    days = ", ".join(DAY_NAMES[day] for day in period["days"])
    return f"{days}, {period['from']} to {period['to']}"


def quiet(ctl, character) -> dict:
    why = quiet_hours.quiet()
    try:
        periods = [_period(period) for period in quiet_hours.load()["periods"]]
    except (OSError, ValueError, RuntimeError):
        periods = []
    now = f"Quiet now: {why}." if why else "Not quiet now."
    buttons = [action(f"Focus for {hours} h", "focus.on", hours=str(hours)) for hours in FOCUS_HOURS]
    modes = [action(f"{row['label'].capitalize()} ({row['button_hours']} h)", "focus.mode", mode=name)
             for name, row in quiet_hours.MODES.items() if name != "focus"]  # it has the buttons below
    return {"items": [item("quiet", now, details=[f"Quiet hours: {line}" for line in periods],
                           actions=modes, look="plain")],
            "actions": [*buttons, action("End focus", "focus.off")]}


def identity_seen(row) -> str:
    """Changes when the thing does, so an old click is refused."""
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


def _opinion_facts(row) -> list:
    who = "set by you" if row.get("by") == opinion_rules.OWNER else "hers"
    basis = str(row.get("basis") or "").replace(":", " ")
    return [("Kind", opinion_rules.kind_of(row)), ("Source", f"{who}, {basis or 'no source'}"),
            ("Age", when(row["updated_at"]) if row.get("updated_at") else "unknown")]


def _waiting_change(state, row) -> dict:
    topic, hers = row["topic"], True
    known = {"id": row["id"], "seen": identity_seen(row),
             "revision": str(opinion_rules.revision(state, "opinion", topic))}
    present = state["opinions"].get(topic, {})
    held = present.get("opinion")
    return item(f"change-{row['id']}", f"She would change her mind on {topic}", hers=hers,
                tag="Waiting for you", facts=_opinion_facts(row),
                fields=[("Now", held or "Nothing: you removed it.", bool(held) and present.get("by") != opinion_rules.OWNER),
                        ("New", row["opinion"], hers), ("Why", row.get("reasoning"), hers)],
                actions=[action("Accept", "opinion.accept",
                                confirm=f"Accept the new opinion on {topic}?", **known),
                         action("Decline", "opinion.decline",
                                confirm=f"Decline the new opinion on {topic}?", **known)])


def _buttons(state, field, name, row) -> list:
    known = {"field": field, "id": name, "seen": identity_seen(row),
             "revision": str(opinion_rules.revision(state, field, name))}
    return [action("Correct", "opinion.correct", ask=f"New wording for {name}?", **known),
            action("Remove", "opinion.remove", ask=f"Why remove {name}?", danger=True, **known)]


def _opinion(state, topic, row) -> dict:
    hers = row.get("by") != opinion_rules.OWNER
    return item(f"opinion-{topic}", topic, hers=hers, facts=_opinion_facts(row),
                fields=[("Opinion", row.get("opinion"), hers), ("Why", row.get("reasoning"), hers),
                        ("Your reason", row.get("owner_reason"), False)],
                actions=_buttons(state, "opinion", topic, row))


def _listed(state, field) -> list:
    dates = state.get("added", {}).get(f"{field}s", {})
    found = []
    for value in state[f"{field}s"]:
        row, known = dates.get(value, {}), opinion_rules.provenance_of(state, f"{field}s", value)
        hers = row.get("by") != opinion_rules.OWNER
        found.append(item(f"{field}-{value}", value, hers=hers, facts=[
            ("Kind", field), ("Source", f"{known['who']}, {known['basis'].replace(':', ' ')}"),
            ("Age", when(row["at"]) if row.get("at") else "unknown")],
            fields=[("Why", known["why"], hers)], actions=_buttons(state, field, value, [value, row])))
    return found


def _note(state, number, row) -> dict:
    hers = row.get("by") != opinion_rules.OWNER
    return item(f"note-{number}", "Note about you", hers=hers,
                facts=[("Source", "hers" if hers else "set by you"),
                       ("Age", when(row["timestamp"]) if row.get("timestamp") else "unknown")],
                fields=[("Note", row.get("note"), hers), ("Your reason", row.get("owner_reason"), False)],
                actions=_buttons(state, "note", number, [number, row]))


def opinions(ctl, character) -> dict:
    state = get_identity_state(character).to_dict()
    items = [_waiting_change(state, row) for row in state.get("waiting", [])]
    items += [_opinion(state, topic, row) for topic, row in state["opinions"].items()]
    items += [_note(state, number, row) for number, row in identity_notes.with_ids(state["relationship_notes"])]
    return {"items": items + _listed(state, "interest") + _listed(state, "dislike")}


def profile_changes(character) -> list:
    """Changes to the owner's own profile that wait; another person's records stay out."""
    items = []
    for person, profile in get_person_profile_store(character).to_dict()["people"].items():
        if of_someone_else(person):
            continue
        items += [_profile_change(profile, row) for row in profile.get("waiting", [])]
    return items


def profile_change_seen(profile, row) -> str:
    """The waiting row and what it would replace."""
    section, key = row["section"], row["key"]
    present = (profile.get("display_name") if section == profile_waiting.NAME[0]
               else profile.get(section, {}).get(key))
    also = _other_names(profile, section, key)  # accepting ends those too
    return identity_seen([row, present, also] if also else [row, present])


def _other_names(profile, section, key) -> dict:
    """The same boundary held under another name."""
    if section != "consent_boundaries":
        return {}
    rows = profile.get(section, {})
    return {name: rows[name] for name in profile_waiting.same_boundary(rows, key) if name != key}


def _profile_change(profile, row) -> dict:
    section, key = row["section"], row["key"]
    what = {"name": "Your name", "preferences": f"Your preference: {key}",
            "consent_boundaries": f"What you allow: {key}"}[section]
    value = str(row.get("value"))
    short = value if len(value) <= 80 else value[:80] + "..."
    if section == profile_waiting.NAME[0]:
        present = profile.get("display_name")
    else:
        present = profile.get(section, {}).get(key, {}).get("value")
        also = [f"{held.get('value')} (as {name})" for name, held in _other_names(profile, section, key).items()]
        present = "; ".join(filter(None, (present, *also)))
    hers = row.get("source_kind") != "user_stated"
    known = {"id": row["id"], "seen": profile_change_seen(profile, row)}
    return item(f"profile-{row['id']}", what, hers=hers, tag="Waiting for you",
                facts=[("Where from", "she guessed it" if hers else "she says you said it"),
                       ("Age", when(row["recorded_at"]) if row.get("recorded_at") else "unknown")],
                fields=[("Now", present or "Nothing is in force.", False), ("New", row.get("value"), hers)],
                actions=[action("Accept", "profile.accept", confirm=f"{what}. Change it to \"{short}\"?", **known),
                         action("Decline", "profile.decline", confirm=f"{what}. Keep it as it is now?", **known)])


def _own_entry(person, profile, section, key, row) -> dict:
    what = "Your name" if section == profile_waiting.NAME[0] else f"Your preference: {key}"
    known = {"section": section, "id": key, "revision": str(row.get("revision", 0))}
    hers = row.get("by") != opinion_rules.OWNER and row.get("source_kind") != "user_stated"
    return item(f"own-{section}-{key}", what, hers=hers, tag="Unsure" if row.get("unsure") else "",
                fields=[("Now", row.get("value"), hers), ("Why", change_log.why(row, to_owner=True), False),
                        ("Unsure", change_log.guesses(row) if row.get("unsure") else "", True)],
                facts=[("Set by", change_log.who(row)),
                       ("Since", when(row["recorded_at"]) if row.get("recorded_at") else "unknown")],
                actions=[*_settle(row, known), action("Change", "profile.change", ask=f"New value for: {what}?", **known),
                         action("Remove", "profile.remove", ask="Why remove it?", danger=True, **known)])


def _settle(row, known) -> list:
    """One button for each side of two guesses that disagree."""
    sides = [*row.get("rivals", [])[-1:], row.get("value")] if row.get("unsure") else []
    return [action(f"It is {str(value)[:40]}", "profile.settle", value=str(value), **known) for value in sides]


def about_you(ctl, character) -> dict:
    """The owner's own name and preferences; boundaries are changed on the command line."""
    profile = get_person_profile_store(character).get_profile(OWNER_PERSON_ID) or {}
    return {"items": [_own_entry(OWNER_PERSON_ID, profile, section, key, row)
                      for (section, key), row in change_log.values(profile).items()
                      if section != "consent_boundaries"]}


def learned(ctl, character) -> dict:
    lines = lessons.listing(character)
    return {"items": [item(f"lesson-{number}", stamps(line), look="compact")
                      for number, line in enumerate(lines)]}


def backups(ctl, character) -> dict:
    settings, kept = auto_backup.settings(), auto_backup.good(auto_backup.folder())
    state = auto_backup.health_state()
    problems = [settings.get("reason") if settings.get("failed_since") else "",
                "The newest good backup is more than 3 days old." if state == "old" else "",
                settings.get("copy_problem") and f"Second copy: {settings['copy_problem']}",
                "" if settings.get("enabled", True) else "Daily backups are turned off."]
    last = when(auto_backup.made_at(kept[-1]).isoformat()) if kept else "none yet"
    return {"items": [item("backups", "Automatic backups", tag="Problem" if any(problems) else "",
                           fields=[("Problem", " ".join(filter(None, problems)), False)],
                           facts=[("Last good", last), ("Good ones kept", len(kept))])]}


def folders(ctl, character) -> dict:
    found, writes = sorted(shared.load().items()), shared.writable()
    items = [item(f"folder-{path}", path, look="compact",
                  tag=("Cloud may read this" if cloud else "This computer only")
                  + (", she may write" if path in writes else ""))
             for path, cloud in found]
    items += [item(f"change-{row['number']}", hands.line(row).strip(), look="compact", tag="File change")
              for row in reversed(changes.rows()[-10:])]
    return {"items": items, "note": "To share or unshare, or take a file change back: sarah_ctl.py files"}


def _job(job) -> dict:
    live = job["state"] in worker_store.LIVE
    stop = [action("Stop", "worker.stop", danger=True, id=job["id"])] if live else []
    return item(job["id"], f"{job['worker']}: {job['state']}", look="compact", actions=stop,
                fields=[("", worker_view.line(job), False)],
                details=[] if live else worker_view.report(job["id"]).splitlines())


def workers(ctl, character) -> dict:
    names = ", ".join(workers_config.workers())
    note = f"Workers: {names}. Start with: sarah_ctl.py workers start" if names else \
        "None is configured: \"workers\" in hive_config.json."
    return {"items": [_job(job) for job in worker_store.jobs()[:10]], "note": note}


def routines(ctl, character) -> dict:
    rows, now = routine_store.load(character)["routines"], time.time()
    items = []
    for row in rows:
        ref = {"id": str(row["id"])}
        switch = action("Off", "routine.off", **ref) if row["on"] else action("On", "routine.on", **ref)
        items.append(item(f"routine-{row['id']}", row["name"], actions=[switch, action("Run now", "routine.run", **ref)],
                          fields=[("", routine_view.line(row, now), False)],
                          details=[routine_view.run_line(run) for run in reversed(row["runs"][-5:])]))
    return {"items": items, "note": "Made and removed with: sarah_ctl.py routines"}
