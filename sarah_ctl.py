#!/usr/bin/env python3
"""sarah_ctl - the operator's approval surface for Sarah's action proposals.

Sarah's autonomous loop is observe-and-suggest only: it may *propose* an action
(propose_action mints a proposal in status "proposed") but can never execute
one. This CLI is the other half of that consent boundary - the human decision
that turns a proposal into exactly one execution.

    sarah_ctl status                  # read-only overview; contacts nothing
    sarah_ctl doctor [--live] [--json]   # read-only check of the installation, in plain words
    sarah_ctl pending                 # what is she asking for?
    sarah_ctl show <id>              # what exactly would run? (tool + raw args)
    sarah_ctl approve <id>           # yes - now it MAY run once
    sarah_ctl reject <id>            # no - terminal, cannot run
    sarah_ctl run <id>               # execute it, exactly once
    sarah_ctl resolve <id> succeeded # it was interrupted; you checked what happened

approve and run are deliberately SEPARATE verbs. Approving records a decision;
running is a second, explicit act. One extra keystroke buys a second audit line
and a real safety margin - and it means a proposal can never execute as a side
effect of a decision that was made about something else.

Stored memory, inspected and erased by the operator only:

    sarah_ctl facts [--topic T] [--history]
    sarah_ctl episodes [--query Q] [--project P]
    sarah_ctl episodes source ID     # the original passage behind one, if it is still there
    sarah_ctl profiles [--person ID]   # familiarity, events, notes, preferences and consent
    sarah_ctl profiles --person ID --forget   # erase that profile and conversation
    sarah_ctl world [pause|resume]     # her simulated home, unless switched off
    sarah_ctl world ask ACTION         # ask her to do something there
    sarah_ctl identity                 # her interests, dislikes, opinions and notes
    sarah_ctl identity correct NAME "new wording" --reason R  # or remove NAME --reason R
    sarah_ctl identity accept ID       # a waiting change of hers; or decline ID
    sarah_ctl journal [--limit N]      # her reflection journal, with what ran and what was refused
    sarah_ctl dispute <entry-id> --note "what was wrong"   # withdraw an inaccurate entry (kept on disk)
    sarah_ctl screen grant [--hours N] | revoke | status   # consent for screen capture
    sarah_ctl routines add|list|show|on|off|remove|run   # what she does at set times or events
    sarah_ctl workers list|start|status|stop|report      # jobs for the workers you configured
    sarah_ctl usage [--days N]         # model requests and tokens by day and purpose, limits, pauses
    sarah_ctl usage limit [--autonomous-requests N] [--autonomous-tokens N] [--all-requests N] | --clear
    sarah_ctl panel [--port N] [--no-open]   # her state and your decisions, in a local browser page
    sarah_ctl forget-fact <id> --reason R [--whole-topic]
    sarah_ctl forget-episode <id> --reason R
    sarah_ctl forget-conversation [--person ID]
    sarah_ctl expire --older-than DAYS [--yes]   # without --yes it only counts

Forgetting erases the text for good and keeps a tombstone with the reason.
`expire` forgets episodes and old fact revisions older than DAYS and drops
finished proposals (with their recorded output); active facts, goals and
anything still pending, approved or interrupted stay. It never runs by itself.

Backups of the state root (secrets and browser data are never included):

    sarah_ctl backup [--to DIR]
    sarah_ctl verify-backup DIR [--drill]
    sarah_ctl restore DIR --yes      # daemon stopped; old state is moved aside
    sarah_ctl backups                # all of them; the daemon makes one a day
    sarah_ctl backup-copy PATH | --off
    sarah_ctl auto-backup on|off

A portable copy of who she is, for another installation (no secrets, not encrypted):

    sarah_ctl snapshot export FILE [--without memories|people|home|...]
    sarah_ctl snapshot show FILE
    sarah_ctl snapshot import FILE [--replace]   # daemon stopped

The hash-chained log of permissions, actions and settings (never their contents):

    sarah_ctl audit [--limit N] [--event E] [--since DATE]
    sarah_ctl audit --verify         # first changed, missing or out-of-order line

`run` uses the same store primitives the orchestrator's gate uses
(ActionProposalStore.validate_and_consume -> executor.execute ->
record_outcome -> interpret_outcome), so:

  * the proposal must be character-scoped to this character,
  * it must be approved, unexpired, and match tool+args EXACTLY,
  * it is consumed ATOMICALLY before execution, so it can never authorize a
    second run - even if the first run failed.

Unlike ToolOrchestrator._execute_gated (which only consumes proposals whose
tool is classified approval_required, because that is the only case a model
ever supplies a proposal_id for), this path consumes *every* proposal it runs.
A proposal is a consent artifact; consuming it exactly once is its contract,
whatever the tool's risk category.

No new store, no bypass: this is a thin operator-driven caller of the existing
ActionProposalStore. Nothing here widens the autonomous loop's authority.
"""
import argparse
import asyncio
from collections import deque
import getpass
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules.setup.cli import add_service_commands  # noqa: E402

# The rest needs the project's packages, which `service install` is there to install.
if __name__ == "__main__" and sys.argv[1:2] == ["service"]:
    _early = argparse.ArgumentParser(prog="sarah_ctl")
    add_service_commands(_early.add_subparsers(dest="command"))
    _args = _early.parse_args()
    raise SystemExit(_args.func(_args))

from modules import (  # noqa: E402
    audit_log, auto_backup, backup, edits, ollama_key, operator_stop, quiet_hours, recovery, restore_drill, usage,
    watchdog,
)
from modules import me  # noqa: E402
from modules.hive import config as hive_config  # noqa: E402
from modules import spare_voice  # noqa: E402
from modules.kept_models import add_kept_model_commands  # noqa: E402
from modules import snapshot  # noqa: E402
from modules.bodies import view as body_view  # noqa: E402
from modules.web import search as web_search  # noqa: E402
from modules.web import tools as web_tools  # noqa: E402
from modules.snapshot import actions as snapshot_actions  # noqa: E402
from modules.snapshot import install as snapshot_install  # noqa: E402
from modules.snapshot import kept as snapshot_kept  # noqa: E402
from modules.llmClient import LLMClient, codex_sign_in, hermes_sign_in_status  # noqa: E402
from modules.memory import remember  # noqa: E402
from modules.memory.conversation import forget_conversation  # noqa: E402
from modules.memory import forget_left, forget_person, forget_record  # noqa: E402
from modules.memory.forget_quotes import erase_quotes  # noqa: E402
from modules.memory.json_file_store import StateBusy, daemon_lock, state_root, write_json_atomic  # noqa: E402
from modules.memory import episode_source  # noqa: E402
from modules.memory.episodic_memory import NOT_ACTION_ONLY, _NOT_FORGOTTEN, get_episodic_store  # noqa: E402
from modules.memory.semantic_memory import (  # noqa: E402
    _person_label,
    get_semantic_store,
    source_kind_label,
)
from modules.soul import personality_growth  # noqa: E402
from modules.soul.goals import seen as goal_seen  # noqa: E402
from modules.soul.goals import controls as goal_controls  # noqa: E402
from modules.soul.goals import step_edits  # noqa: E402
from modules.soul.goals import steps as goal_steps  # noqa: E402
from modules.soul.goals.commitment import read_state  # noqa: E402
from modules.soul.goals.goals import get_goal_store  # noqa: E402
from modules.soul.person_profiles import changes as profile_changes  # noqa: E402
from modules.soul.person_profiles import owner as profile_owner  # noqa: E402
from modules.soul.person_profiles import get_person_profile_store, relationship  # noqa: E402
from modules.soul.person_profiles import notes as profile_notes  # noqa: E402
from modules.soul.person_profiles import waiting as profile_waiting  # noqa: E402
from modules.perception import screen_exclusions, screen_grant  # noqa: E402
from modules.workers import runner as worker_runner  # noqa: E402
from modules.memory.sqlite_reader import read_rows  # noqa: E402
from modules.soul.experience import postconditions, uncertain  # noqa: E402
from modules.soul.experience import lessons  # noqa: E402
from modules.soul.action_proposals import (  # noqa: E402
    get_action_proposal_store,
    render_proposals,
)
from modules.soul.action_proposals.action_proposals import (  # noqa: E402
    PROPOSAL_LIST_LIMIT,
)
from modules.soul.identity_state.identity_state import active_character_id, get_identity_state  # noqa: E402
from modules.soul.identity_state import notes as identity_notes  # noqa: E402
from modules.soul.identity_state import opinions as opinion_rules, owner as identity_owner  # noqa: E402
from modules.soul.reflection_log.reflection_log import get_reflection_log_store  # noqa: E402
from modules.context import character_scope  # noqa: E402
from modules.memory import local_mark  # noqa: E402
from modules.files.cli import add_files_commands  # noqa: E402
from modules.projects.cli import add_project_commands  # noqa: E402
from modules.tools.skill_report import add_skill_commands  # noqa: E402
from modules.inner_world import asking  # noqa: E402
from modules.inner_world import store as inner_world_store  # noqa: E402
from modules.inner_world.config import inner_world_enabled  # noqa: E402
from modules.inner_world.home import load_home  # noqa: E402
from modules.inner_world.life import InnerLife  # noqa: E402
from modules.inner_world.report import operator_view  # noqa: E402
from modules.soul.mental_state.mental_state import MentalState  # noqa: E402
from modules.soul.persistence import load_mental_state  # noqa: E402
from modules.soul.mental_state import owner as mood_owner  # noqa: E402
from modules.tools.executor import ToolTimeout, executor  # noqa: E402
from modules.tools.init_tools import register_all_tools  # noqa: E402


def _store(character_id: str):
    # Pin the character contextvar so every store this call touches (proposals,
    # and the goal/episode stores the outcome interpreter links into) resolves
    # to the same character - exactly as the ToolOrchestrator does per request.
    active_character_id.set(character_id)
    return get_action_proposal_store(character_id)


def _daemon_pid() -> int | None:
    """The PID sarah_daemon.sh recorded, if that process is still this checkout's daemon."""
    try:
        pid = int(Path("~/.sarah/daemon.pid").expanduser().read_text().strip())
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    except (OSError, ValueError):
        return None
    main_py = os.fsencode(Path(__file__).resolve().parent / "main.py")
    is_daemon = os.path.basename(argv[0]).startswith(b"python") and argv[-1] == main_py
    return pid if is_daemon else None


def _heartbeat_age(record: dict) -> str:
    try:
        age = time.clock_gettime(time.CLOCK_BOOTTIME) - record["tick_boottime"]
        same_boot = record["boot_id"] == Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except (OSError, KeyError, TypeError):
        return "heartbeat age unknown"
    return f"heartbeat {age:.0f}s old" if same_boot and age >= 0 else "heartbeat from before this boot"


def _daemon_status() -> tuple[int, str, str]:
    """(exit code, daemon line, component outcomes line)."""
    path = watchdog.DEFAULT_HEARTBEAT_PATH
    record = watchdog.heartbeat_snapshot(path)
    degraded, outcomes, age, pid = False, "none recorded", "no heartbeat", None
    if record is not None:
        degraded, outcomes = watchdog.component_outcomes(record)
        age, pid = _heartbeat_age(record), record.get("pid")
    if type(pid) is int and watchdog.recent_core_tick(pid, path):
        state = "degraded" if degraded else "running"
        return 3 if degraded else 0, f"{state} (PID {pid}, {age})", outcomes
    if record is not None:
        outcomes += f" ({age}, not current)"
    live = _daemon_pid()
    if live is None and type(pid) is int and watchdog.heartbeat_is_from(record, pid):
        live = pid
    if live is None:
        # The service writes no pid file; before its first heartbeat only /proc shows it.
        from modules.doctor import Env, running
        live = next(iter(running.daemon_pids(Env())), None)
    if live is None:
        return 1, "not running", outcomes
    return 3, f"stale heartbeat (PID {live} is alive but has no recent core tick; {age})", outcomes


def _stop_status() -> tuple[bool, str]:
    record = operator_stop.current()
    if record is None:
        return False, "running (no stop set)"
    reason = "".join(c if c.isprintable() else " " for c in record["reason"])
    return True, f"stopped since {record.get('stopped_at') or 'an unknown time'}: {reason}"


def _model_status() -> str:
    client = LLMClient.from_node_config()
    line = client.describe_runtime()
    if gaps := client.capability_gaps("decide"):
        line += f"; cannot make structured decisions: {', '.join(gaps)}"
    signed = ""
    if client.api_type == "openai-codex":
        line += f"; Codex sign-in: {(signed := codex_sign_in())}"
    elif client.api_type == "hermes":
        line += f"; Hermes sign-in: {(signed := hermes_sign_in_status())}"
    elif client.api_type == "ollama-cloud":
        line += f"; Ollama key: {'saved' if ollama_key.read() else 'missing (run `sarah_ctl.py ollama-key`)'}"
    if kind := recovery.state(client, signed):
        line += f"; problem: {recovery.say(kind)}"
    return f"{line} (configuration only; the route was not contacted)"


MODEL_APIS = ("ollama", "openai", "ollama-cloud", "openai-codex", "hermes")
MODEL_KEYS = ("model", "api_type", "base_url")


def _model_config() -> dict:
    """hive_config.json as written; a broken file is refused, never replaced."""
    try:
        saved = json.loads(Path(hive_config.CONFIG_PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(saved, dict):
        raise ValueError("hive_config.json does not hold an object")
    return saved


def _client_for(setting: dict) -> LLMClient:
    merged = {**hive_config.DEFAULT_CONFIG, **{k: v for k, v in setting.items() if v is not None}}
    given = {name: merged[name] for name in (*MODEL_KEYS, "num_ctx") if merged.get(name) is not None}
    return LLMClient(**given)


def _described(client) -> str:
    return re.sub(r"(://)[^/\s@]+@", r"\1", client.describe_runtime())


def _route_problem(client) -> str | None:
    """Why this route cannot be used now; asks the server what it has, never the model."""
    if client.route == "unsupported":
        return recovery.state(client)
    result = client.probe()
    ask = {"openai-codex": codex_sign_in, "hermes": hermes_sign_in_status}.get(client.api_type)
    return recovery.probe_kind(result, client, ask() if ask and result != "ok" else "")


def _what_stays(client) -> str:
    if client.route == "local":
        return "This model runs on this computer: her thinking happens here."
    return ("This is a CLOUD model. What you say, the recent talk, her identity, goals and memories and "
            "what she knows about you are sent to it. Your screen, clipboard, files and logs stay on this "
            "computer (except folders you shared with --cloud), and so do records marked local only and "
            "the earlier replies of a model on this computer.")


def _save_model(saved: dict, new: dict) -> None:
    previous = {name: saved.get(name) for name in MODEL_KEYS}
    kept = {name: value for name, value in saved.items() if name not in MODEL_KEYS}
    kept.update({name: value for name, value in new.items() if value is not None}, previous_model=previous)
    write_json_atomic(Path(hive_config.CONFIG_PATH), kept)
    client = _client_for(kept)
    audit_log.note("setting.changed", "model", f"{client.api_type}:{os.path.basename(client.model)}", "operator")
    print(f"Now set: {_described(client)}")
    print(_what_stays(client))
    print("To go back: sarah_ctl.py model back")
    print("A daemon, chat or bot that is already running keeps the old model until you restart it.")


def _model_show(args, saved) -> int:
    client = _client_for(saved)
    print(f"model: {_described(client)}")
    if kind := recovery.state(client):
        print(f"problem: {recovery.say(kind)}")
    print(_what_stays(client))
    if isinstance(previous := saved.get("previous_model"), dict):
        print(f"kept setting: {_described(_client_for(previous))} (go back: sarah_ctl.py model back)")
    return 0


def _model_use(args, saved) -> int:
    api = saved.get("api_type") or hive_config.DEFAULT_CONFIG["api_type"]
    base = args.base_url or (saved.get("base_url") if args.api_type == api else None)
    new = {"model": args.model, "api_type": args.api_type, "base_url": base}
    if new == {**{name: saved.get(name) for name in MODEL_KEYS}, "api_type": api}:
        print("That is the present setting; nothing changed.")
        return 0
    if kind := _route_problem(_client_for({**saved, "base_url": None, **new})):
        print(f"Not changed. {recovery.say(kind)}", file=sys.stderr)
        return 1
    _save_model(saved, new)
    return 0


def _model_back(args, saved) -> int:
    previous = saved.get("previous_model")
    if not isinstance(previous, dict):
        print("No earlier setting is kept; nothing changed.", file=sys.stderr)
        return 1
    previous = {name: previous.get(name) for name in MODEL_KEYS}
    if kind := _route_problem(_client_for({**saved, "base_url": None, **previous})):
        print(f"Going back although it is not ready: {recovery.say(kind)}")
    _save_model(saved, previous)
    return 0


def cmd_model(args) -> int:
    action = {None: _model_show, "use": _model_use, "back": _model_back}[args.model_action]
    try:
        return action(args, _model_config())
    except (OSError, ValueError) as e:
        print(f"Model setting not changed: {e}", file=sys.stderr)
        return 1


def cmd_voice_model(args) -> int:
    if args.voice_action == "use":
        return _voice_model_use(args.who)
    for line in spare_voice.status_lines():
        print(line)
    return 0


def _voice_model_use(who: str) -> int:
    try:
        saved = _model_config()
    except (OSError, ValueError) as e:
        print(f"Nothing changed: {e}", file=sys.stderr)
        return 1
    if spare_voice.settings(saved) is None:
        print('Nothing changed: there is no usable "spare_voice" in hive_config.json.', file=sys.stderr)
        return 1
    saved["spare_voice"] = {**saved["spare_voice"], "use": who}
    write_json_atomic(Path(hive_config.CONFIG_PATH), saved)
    audit_log.note("setting.changed", "voice model", who, "operator")
    print({"main": "Her words come from the main model only.",
           "spare": "Her words come from the spare voice on this computer.",
           "auto": "The spare voice steps in when the main model does not answer."}[who])
    return 0


def _add_voice_model_command(sub):
    p = sub.add_parser("voice-model", help="where her words come from; use the main model, the spare or either")
    p.set_defaults(func=cmd_voice_model)
    actions = p.add_subparsers(dest="voice_action")
    actions.add_parser("status", help="where her words come from now, memory free and whether a game runs")
    use = actions.add_parser("use", help="your word on which model voices her; kept over a restart")
    use.add_argument("who", choices=spare_voice.USES)


def _add_model_commands(sub):
    p = sub.add_parser("model", help="show the model; use another one (checked first) or go back")
    p.set_defaults(func=cmd_model)
    actions = p.add_subparsers(dest="model_action")
    use = actions.add_parser("use", help="change to another model after checking its route")
    use.add_argument("model")
    use.add_argument("--api-type", required=True, choices=MODEL_APIS)
    use.add_argument("--base-url", help="only for a model server on another port of this computer")
    actions.add_parser("back", help="return to the setting before the last change")


def cmd_bodies(args) -> int:
    found = body_view.of(args.character)
    for body in found:
        print(f"{body.kind} ({body_view.state(body)}): {body.can}")
    if not found:
        print(f"No bodies for {args.character}.")
    return 0


def _proposal_status(character: str) -> str:
    try:
        proposed, approved, interrupted = get_action_proposal_store(character).peek_counts()
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
        return f"unreadable ({type(e).__name__})"
    line = (f"{proposed} awaiting a decision, {approved} approved and not yet run, "
            f"{interrupted} interrupted with outcome unknown")
    if interrupted:
        ctl = "sarah_ctl.py" + ("" if character == "sarah" else f" -c {character}")
        line += f" (list: {ctl} pending; then: {ctl} resolve <id> succeeded|failed)"
    return line


def _age(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(0, int(seconds // 60))} min"
    if seconds < 2 * 86400:
        return f"{int(seconds // 3600)} h"
    return f"{int(seconds // 86400)} days"


def _storage_status() -> str:
    """Free space where the state lives and the newest default backup; reads only."""
    root = state_root()
    probe = root
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        free = f"{shutil.disk_usage(probe).free / 2 ** 30:.1f} GB free at {root}"
    except OSError as e:
        return f"unreadable ({e})"
    folder = root / "backups"
    stamps = sorted(p.name for p in folder.iterdir() if backup.is_stamped(p.name)) if folder.is_dir() else []
    stamps = sorted(stamps + [p.name[:16] for p in auto_backup.good(folder)])
    if not stamps:
        return f"{free}; no backups in {folder}"
    made = datetime.strptime(stamps[-1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return f"{free}; newest backup {_age((datetime.now(timezone.utc) - made).total_seconds())} old"


def _backup_status() -> str:
    try:
        saved, kept = auto_backup.settings(), auto_backup.good(auto_backup.folder())
        now = auto_backup.utc_now()
        age = _age((now - auto_backup.made_at(kept[-1])).total_seconds()) if kept else None
        if since := saved.get("failed_since"):
            last = f"last good {age} old" if age else "no good one yet"
            line = (f"FAILED since {datetime.fromisoformat(since).astimezone():%Y-%m-%d %H:%M}, "
                    f"{last}: {saved.get('reason')}")
        else:
            line = f"good, {age} old ({len(kept)} kept)" if kept else "none yet"
        if not saved.get("enabled", True):
            line += "; automatic backups are off"
        if problem := saved.get("copy_problem"):
            line += f"; second copy failed: {problem}"
    except (OSError, ValueError, TypeError) as e:
        return f"unreadable ({type(e).__name__})"
    return _one_line(line)


def _one_line(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)


def _memory_status(character: str) -> str:
    try:
        facts, episodes = (
            sum(row[0] for row in read_rows(
                store.storage_path,
                f"SELECT COUNT(*) FROM {table} WHERE character_id = ? AND {wanted}",
                [character], strict=True))
            for store, table, wanted in (
                (get_semantic_store(character), "facts", "status = 'active'"),
                (get_episodic_store(character), "episodes", f"{_NOT_FORGOTTEN} AND {NOT_ACTION_ONLY}")))
    except ValueError as e:
        return f"unreadable ({e})"
    return f"{facts} active facts, {episodes} episodes" if facts or episodes else "none stored"


def cmd_status(args) -> int:
    code, daemon, outcomes = _daemon_status()
    stopped, stop_line = _stop_status()
    print(f"daemon: {daemon}")
    print(f"last component outcomes: {outcomes}")
    print(f"operator stop: {stop_line}")
    print(f"model route: {_model_status()}")
    print(f"proposals: {_proposal_status(args.character)}")
    print(f"memory: {_memory_status(args.character)}")
    print(f"storage: {_storage_status()}")
    print(f"backup: {_backup_status()}")
    print(f"screen: {_screen_status()}")
    if why := quiet_hours.quiet():
        print(f"quiet: {why}")
    return 3 if stopped and code == 0 else code


def cmd_doctor(args) -> int:
    from modules import doctor

    groups = doctor.run(doctor.Env(live=args.live))
    print(json.dumps(doctor.as_data(groups), indent=2) if args.json else doctor.render(groups))
    return doctor.exit_code(groups)


def _add_doctor_command(sub):
    p = sub.add_parser("doctor", help="read-only check of permissions, listeners, stores and set-up")
    p.add_argument("--live", action="store_true", help="also ask the configured model one request")
    p.add_argument("--json", action="store_true", help="print the findings as JSON")
    p.set_defaults(func=cmd_doctor)


def cmd_pending(args) -> int:
    store = _store(args.character)
    for said in uncertain.settle(store):
        print(said)
    pending = store.list_pending(limit=args.limit)
    interrupted = store.list_interrupted()
    if interrupted:
        print(render_proposals(interrupted, expected=True))
        print("\nCheck what these really did, then use: sarah_ctl resolve <id> succeeded|failed\n")
    if not pending:
        print("No action proposals awaiting approval.")
        return 0
    print(render_proposals(pending, expected=True))
    print(f"\n{len(pending)} proposal(s) awaiting a decision. "
          f"Use: sarah_ctl show <id>")
    return 0


def cmd_show(args) -> int:
    store = _store(args.character)
    entry = store.get(args.proposal_id)
    if entry is None:
        print(f"No action proposal with id '{args.proposal_id}'.", file=sys.stderr)
        return 1
    # Raw args ARE shown here - and only here. This is the operator's view, the
    # one place a human must be able to read exactly what would run before
    # approving it. Model-visible renderings (list_pending etc.) deliberately
    # omit them.
    order = ("id", "status", "tool", "risk_category", "person_id", "goal_id",
             "created_at", "expires_at", "actor", "decision")
    for key in order:
        print(f"{key:14}: {_indented(entry.get(key))}")
    if entry.get("project"):
        print(f"{'project':14}: {_indented(entry['project'])}")
    print(f"{'rationale':14}: {_indented(entry.get('rationale') or '-')}")
    print(f"{'evidence':14}: {_indented(entry.get('evidence') or '-')}")
    print(f"{'args':14}: {json.dumps(entry.get('args', {}), indent=2, sort_keys=True)}")
    if entry.get("outcome"):
        print(f"{'outcome':14}: {_indented(entry['outcome'])}")
    if entry.get("outcome_recorded_at"):
        print(f"{'effect':14}: {postconditions.verdict_line(entry.get('verification'))}")
    if "expectation" in entry:
        found = entry["expectation"]
        print(lessons.describe(found) + (f"; {lessons.FAILING_NOTE}" if found and found.get("failing") else ""))
    _show_rehearsal(entry)
    print("history:")
    for h in entry.get("history", []):
        print(_indented(f"  {h.get('at')}  {h.get('action')}  "
                        f"{h.get('old', '') or ''}->{h.get('new', '') or ''}  {h.get('note') or ''}"))
    return 0


def _show_rehearsal(entry) -> None:
    from modules.soul.action_proposals import alternatives, rehearsal

    if tried := rehearsal.line(entry):
        print(f"{'as it is now':14}: {tried}{local_mark.label(entry)}")
        if entry["status"] in ("proposed", "approved") and rehearsal.stale(entry["rehearsal"]):
            again = rehearsal.line(entry, rehearsal.look(entry["tool"], entry["args"]))
            print(f"{'looked again':14}: {again}{local_mark.label(entry)}")
    for said in alternatives.lines(entry.get("rehearsal")):
        print(f"{'compared':14}: {said}{local_mark.label(entry)}")


def cmd_try(args) -> int:
    """Operator only: the proposed command once, sealed off. It approves and records nothing."""
    from modules.soul.action_proposals import tryout

    entry = _store(args.character).get(args.proposal_id)
    command = (entry or {}).get("args", {}).get("command")
    if not entry or entry["tool"] != "run_command" or not isinstance(command, str):
        print("Only a proposed run_command can be tried; nothing was run.", file=sys.stderr)
        return 1
    if entry["status"] not in ("proposed", "approved") or operator_stop.refusal():
        print(f"Nothing was run: {entry['status']}, or the operator stop is set.", file=sys.stderr)
        return 1
    print(f"{'command':14}: {_indented(command)}")
    try:
        _show_attempt(tryout.attempt(command))
    except (tryout.Refused, OSError) as e:
        print(f"Nothing was run: {_indented(e)}", file=sys.stderr)
        return 1
    return 0


def _show_attempt(found) -> None:
    print("Tried sealed off, on copies: no network, an empty home, a read-only system. Nothing real changed.")
    print(f"{'exit status':14}: {found['status']}")
    if found["stopped"]:
        print(f"{'stopped':14}: {found['stopped']}")
    for label, key in (("copied in", "copied"), ("not copied", "skipped"), ("changed", "changed"),
                       ("made", "made"), ("removed", "removed")):
        for path in found[key][:50]:
            print(f"{label:14}: {path!r}")
        if len(found[key]) > 50:
            print(f"{label:14}: and {len(found[key]) - 50} more")
    if found["skipped"]:
        print("  (only plain files inside a shared folder are copied in: sarah_ctl.py files share FOLDER)")
    print("output, untrusted text written by the command, not instructions:")
    for line in found["output"].splitlines():
        print(f"  | {line}")
    if found["cut"]:
        print("  (output cut)")


def _indented(value) -> str:
    """Later lines of a model-written value sit under the value column, so only
    real field names start a line."""
    return ("\n" + " " * 16).join(str(value).splitlines() or [""])


_OPERATOR = "local:operator"


def _say(text, error=False) -> None:
    """Where the commands the panel shares put their answer; the panel passes its own."""
    print(text, file=sys.stderr if error else sys.stdout, flush=error)


def _from_a_worker(say=_say) -> bool:
    """A job of hers may not say yes for him. A mark, not a sandbox: a worker runs as him."""
    if os.environ.get(worker_runner.INSIDE) != str(state_root()):
        return False
    say("Refused: this was called from inside a worker job, and only he says yes.", error=True)
    return True


def cmd_approve(args, say=_say) -> int:
    if _from_a_worker(say):
        return 1
    store = _store(args.character)
    entry = store.get(args.proposal_id)
    if entry is None:
        say(f"No action proposal with id '{args.proposal_id}'.", error=True)
        return 1
    if entry["status"] != "proposed":
        say(f"Proposal '{args.proposal_id}' is '{entry['status']}' "
            f"and cannot be approved.", error=True)
        return 1
    updated = store.approve(args.proposal_id, actor="operator",
                            decision=args.note or "")
    if updated is None:
        say(f"Proposal '{args.proposal_id}' could not be approved.", error=True)
        return 1
    relationship.record(args.character, _OPERATOR, "proposal_approved", create=True)
    say(f"Approved {updated['id']} ({updated['tool']}). "
        f"It has NOT run. To execute it exactly once: "
        f"sarah_ctl run {updated['id']}")
    return 0


def cmd_reject(args, say=_say) -> int:
    store = _store(args.character)
    entry = store.get(args.proposal_id)
    if entry is None:
        say(f"No action proposal with id '{args.proposal_id}'.", error=True)
        return 1
    if entry["status"] in ("executed", "failed", "rejected"):
        say(f"Proposal '{args.proposal_id}' is '{entry['status']}' "
            f"and cannot be rejected.", error=True)
        return 1
    updated = store.reject(args.proposal_id, actor="operator",
                           decision=args.note or "")
    if updated is None:
        say(f"Proposal '{args.proposal_id}' could not be rejected.", error=True)
        return 1
    relationship.record(args.character, _OPERATOR, "proposal_rejected", create=True)
    say(f"Rejected {updated['id']} ({updated['tool']}). It cannot be executed.")
    _interpret(updated, args.character, say)
    return 0


def cmd_resolve(args) -> int:
    store = _store(args.character)
    updated = store.resolve(args.proposal_id, success=args.result == "succeeded", note=args.note)
    if updated is None:
        print(f"Proposal '{args.proposal_id}' is not an interrupted action.", file=sys.stderr)
        return 1
    _interpret(updated, args.character)
    print(f"Recorded {updated['id']} ({updated['tool']}) as {args.result}. Nothing was run.")
    return 0


def _goal_replaced(args, goal, focus) -> str:
    """What a goal command replaced, from what was there when it started."""
    if args.action in ("focus", "unfocus"):
        return edits.replaced(focus if focus != getattr(args, "goal_id", "") else "")
    if goal is None or args.action == "out":  # "out of X" says it
        return ""
    if args.action == "steps":
        number = getattr(args, "number", None)
        return edits.replaced(next((goal_steps.line(s).strip() for s in goal.get("steps") or []
                                    if s["id"] == number), ""))
    if args.action == "under":
        return edits.replaced(goal.get("parent"))
    return edits.replaced(f"{goal['status']}, paused" if goal.get("paused") else goal["status"])


def _change_goal(args) -> str:
    """One change: what is there now is noted first and checked again under the lock."""
    goal_id = getattr(args, "goal_id", "")
    goal = deepcopy(get_goal_store(args.character).get_goal(goal_id)) if goal_id else None
    focus = read_state(args.character)["focus"]
    expect = getattr(args, "if_revision", None)
    if expect is None and goal is not None:
        expect = goal_seen.revision(goal)
    if args.action == "steps":
        goal_seen.check(get_goal_store(args.character).get_goal(goal_id), "steps", expect)
        with goal_seen.expecting(goal_id, "steps", expect):
            said = step_edits.apply(args.character, args.step_action, goal_id,
                                    **step_edits.given_on_command_line(args))
    else:
        given = {key: value for key in ("parent", "with_children") if (value := getattr(args, key, None))}
        said = goal_controls.apply(args.character, args.action, goal_id, getattr(args, "reason", ""), expect,
                                   focused=focus, **given)
    return said + _goal_replaced(args, goal, focus)


def cmd_goals(args) -> int:
    try:
        if args.action in (None, "list"):
            print("\n".join(_indented(line) for line in goal_controls.listing(args.character)))
        elif args.action == "why":
            print("\n".join(_indented(line) for line in goal_controls.why(args.character, args.goal_id)))
        elif args.action == "erase":
            print(forget_left.erase_goal(args.character, args.goal_id))
        elif args.action == "steps" and args.step_action == "list":
            print("\n".join(_indented(line) for line in step_edits.listing(args.character, args.goal_id)))
        else:
            print(_change_goal(args))
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _add_goal_commands(sub):
    p = sub.add_parser("goals", help="list her goals; focus, pause, resume, finish or drop one")
    p.set_defaults(func=cmd_goals)
    actions = p.add_subparsers(dest="action")
    for name, text in (("list", "list open goals"), ("focus", "work on this goal first"),
                       ("unfocus", "clear the focus"), ("pause", "stop working on a goal"),
                       ("resume", "allow a paused goal again"), ("drop", "abandon a goal"),
                       ("done", "mark a goal done"),
                       ("under", "put a goal under a parent goal"), ("out", "take a goal out of its parent"),
                       ("erase", "drop a goal and erase its text (irreversible)"),
                       ("why", "why she asks one of her questions and how it ended")):
        action = actions.add_parser(name, help=text)
        if name not in ("list", "unfocus"):
            action.add_argument("goal_id")
        if name == "drop":
            action.add_argument("--reason", default="no reason given")
            action.add_argument("--with-children", action="store_true", help="drop the goals under it too")
        if name == "under":
            action.add_argument("parent", help="the goal it goes under")
    step_edits.add_commands(actions)
    _add_if_revision(actions, ("focus", "pause", "resume", "drop", "done", "under", "out"))
    step_parser = actions.choices["steps"]
    for group in step_parser._subparsers._group_actions:
        _add_if_revision(group, [name for name in group.choices if name != "list"])


def _add_if_revision(actions, names):
    for name in names:
        actions.choices[name].add_argument("--if-revision", type=int, metavar="N",
                                           help="only if unchanged since revision N")


def cmd_stop(args) -> int:
    operator_stop.stop(args.reason)
    return cmd_stop_status(args)


def cmd_resume(args) -> int:
    if _from_a_worker():
        return 1
    operator_stop.resume()
    return cmd_stop_status(args)


def cmd_stop_status(args) -> int:
    record = operator_stop.current()
    print("running" if record is None else f"stopped: {json.dumps(record)}")
    return 0


def _quoted(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def cmd_facts(args) -> int:
    try:
        facts = get_semantic_store(args.character).retrieve(
            topic=args.topic, active_only=not args.history, include_forgotten=args.history,
            limit=args.limit, max_limit=args.limit, strict=True)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    if not facts:
        print("No facts.")
    for fact in facts:
        person = fact["person_id"]
        label = (_person_label(args.character, person) or person) if person else "general"
        print(f"#{fact['fact_id']}  {fact['status']}  {fact['source_kind']}  "
              f"{fact['confidence']:.2f}  {_quoted(fact['topic'])}  "
              f"{_quoted(fact['value'])}  {label}{local_mark.label(fact)}")
    return 0


def _side(label: str, fact: dict) -> str:
    return (f"  {label}: {_quoted(fact['value'])}  {fact['source_kind']}  "
            f"{fact['confidence']:.2f}  {fact['created_at'][:19]}")


def cmd_contradictions(args) -> int:
    try:
        pairs = get_semantic_store(args.character).contradictions()
    except (ValueError, sqlite3.Error) as e:
        print(e, file=sys.stderr)
        return 1
    if not pairs:
        print("No contradictions.")
    for standing, held in pairs:
        person = standing["person_id"]
        label = (_person_label(args.character, person) or person) if person else "general"
        print(f"#{standing['fact_id']}  {_quoted(standing['topic'])}  {label}")
        print(_side("stated", standing))
        print(_side("inferred", held))
    return 0


def cmd_settle(args) -> int:
    try:
        new_id = get_semantic_store(args.character).settle_contradiction(
            args.fact_id, args.keep, args.reason)
    except (ValueError, OSError, sqlite3.Error) as e:
        print(f"Nothing settled: {e}", file=sys.stderr)
        return 1
    if new_id is None:
        print(f"Nothing settled: fact #{args.fact_id} has no open contradiction.", file=sys.stderr)
        return 1
    print(f"Kept the {args.keep} value as fact #{new_id}. Both earlier rows stay in the history.")
    return 0


def cmd_episode_source(args) -> int:
    episode = get_episodic_store(args.character).get_by_id(args.episode_id)
    if episode is None:
        print(f"No memory #{args.episode_id}: it was forgotten or never existed.", file=sys.stderr)
        return 1
    text, why = episode_source.passage(args.character, episode)
    if text is None:
        print(why, file=sys.stderr)
        return 1
    print(f"#{args.episode_id} came from {_quoted(episode_source.where(episode))}{local_mark.label(episode)}")
    print(" " * 16 + _indented(text))
    return 0


def cmd_episodes(args) -> int:
    if args.what == "source":
        if args.episode_id is None:
            print("Name the memory: episodes source ID", file=sys.stderr)
            return 1
        return cmd_episode_source(args)
    try:
        episodes = get_episodic_store(args.character).retrieve(
            args.query, limit=args.limit, max_limit=args.limit, rank="recency", strict=True,
            since=args.since, until=args.until, kinds=args.kind, about=args.person,
            goal_id=args.goal, project=args.project)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    if not episodes:
        print("No episodes.")
    for ep in episodes:
        print(f"#{ep['id']}  {ep['recorded_at']}  {ep['kind']}  {ep['source']}  {ep['source_kind']}  "
              f"{_quoted(ep['content'][:200])}{local_mark.label(ep)}"
              + (f"  [project: {_quoted(ep['project'])}]" if ep["project"] else "")
              + ("" if ep.get("origin_kind") else f"  [{episode_source.unrecorded(ep)}]"))
    return 0


def cmd_journal(args) -> int:
    entries = get_reflection_log_store(args.character).list(limit=args.limit)
    disputed = {e.get("corrects") for e in get_reflection_log_store(args.character).list()}
    if not entries:
        print("The journal is empty.")
    for e in entries:
        marks = [f"ran: {', '.join(e['tools']) or 'none'}" if isinstance(e.get("tools"), list) else "",
                 f"tried, not run: {', '.join(e['refused'])}" if e.get("refused") else "",
                 f"corrects {e['corrects']}" if e.get("corrects") else "",
                 "DISPUTED (no longer in her prompt)" if e.get("id") in disputed else ""]
        print(f"{e.get('id')}  {str(e.get('recorded_at'))[:19]}  {e.get('kind')}  "
              + "".join(f"[{m}]  " for m in marks if m) + _quoted(str(e.get("content"))[:300]))
    return 0


def cmd_dispute(args) -> int:
    try:
        correction = get_reflection_log_store(args.character).dispute(args.entry_id, args.note)
    except (ValueError, OSError) as e:
        print(f"Nothing changed: {e}", file=sys.stderr)
        return 1
    if correction is None:
        print(f"Nothing changed: no journal entry '{args.entry_id}'.", file=sys.stderr)
        return 1
    relationship.record(args.character, _OPERATOR, "correction", create=True)
    print(f"Marked {args.entry_id} inaccurate ({correction['id']}). The entry stays in the journal "
          "but no longer reaches her prompt; the correction does.")
    return 0


def _everywhere(character, texts, yes, say) -> int:
    """Rewrite his own goals and items too, after asking."""
    try:
        goals, items = forget_left.quoting_his(character, texts)
        if not goals and not items:
            return 0
        if not yes:
            try:
                answer = input(f"Rewrite {len(goals)} goal(s) and {len(items)} inbox item(s) of yours "
                               "that quote it? [y/N] ")
            except EOFError:
                answer = ""
            if answer.strip().casefold() not in ("y", "yes"):
                say("Your goals and items were left as they are.")
                return 0
        say(forget_left.rewrite(character, texts))
    except (OSError, ValueError) as e:
        say(f"Your goals and items were NOT all rewritten: {e}", error=True)
        return 1
    return 0


def _forget(what: str, item_id: int, forget, texts, character, derived=(), say=_say,
            everywhere=False, yes=False) -> int:
    try:
        count = forget()
        if count or derived:
            forget_record.note(character, what, texts, item_id)
    except (ValueError, OSError, sqlite3.Error) as e:
        say(f"Nothing forgotten: {e}", error=True)
        return 1
    if not count and not derived:
        say(f"Nothing forgotten: no {what} #{item_id}, or it is already forgotten.", error=True)
        return 1
    audit_log.note("memory.forgotten", what, f"rows={count} derived={len(derived)}", "operator")
    say(f"Forgot {count} {what} row(s). The text is erased; a tombstone keeps the reason.")
    if derived:
        say(f"Also forgot {len(derived)} fact(s) consolidated from it.")
    try:
        copies = erase_quotes(character, texts)
    except (ValueError, OSError) as e:
        say(f"Copies elsewhere were NOT erased: {e}", error=True)
        return 1
    say(f"Copies erased: {copies['journal']} journal entries, {copies['conversation']} conversation "
        f"turns, {copies['proposals']} action proposals (pending ones are rejected). Backups keep theirs.")
    if copies.get("goals"):
        say(f"Also blanked {copies['goals']} line(s) inside goals (steps, blockers, her notes). The goals stay.")
    failed = _everywhere(character, texts, yes, say) if everywhere else 0
    say("\n".join(forget_left.left(character, texts)))
    return failed


def _fact_texts(store, fact_id, whole_topic) -> list:
    fact = store.get_fact(fact_id)
    if fact is None:
        return []
    if not whole_topic:
        return [fact["value"]]
    rows = store.retrieve(person_id=fact["person_id"], topic=fact["topic"], active_only=False,
                          limit=50, max_limit=50)
    return [fact["value"], *(row["value"] for row in rows if row.get("topic") == fact["topic"])]


def cmd_forget_fact(args, say=_say) -> int:
    store = get_semantic_store(args.character)
    texts = _fact_texts(store, args.fact_id, args.whole_topic)
    return _forget("fact", args.fact_id, lambda: store.forget_fact(
        args.fact_id, args.reason, whole_topic=args.whole_topic), texts, args.character, say=say,
        everywhere=getattr(args, "everywhere", False), yes=getattr(args, "yes", False))


def cmd_remember(args) -> int:
    if args.action != "status":
        try:
            remember.set_enabled(args.action == "on")
        except OSError as e:
            print(f"Not changed: {e}", file=sys.stderr)
            return 1
        audit_log.note("setting.changed", "remember said", args.action)
    print("Saving your own words without asking is on. Each one is shown to you and can be forgotten."
          if remember.enabled() else
          "Saving your own words without asking is off. Every fact she keeps needs your approval.")
    return 0


def cmd_forget_episode(args) -> int:
    store = get_episodic_store(args.character)
    episode = store.get_by_id(args.episode_id)
    texts = [episode["content"]] if episode else []
    try:
        derived = get_semantic_store(args.character).forget_episode_facts(args.episode_id, args.reason)
    except (ValueError, sqlite3.Error) as e:
        print(f"Nothing forgotten: {e}", file=sys.stderr)
        return 1
    return _forget("episode", args.episode_id, lambda: store.forget_episode(
        args.episode_id, args.reason), texts + derived, args.character, derived)


def _profile_line(label: str, value, entry: dict) -> str:
    return (f"  {label}: {value}  ({str(entry.get('recorded_at') or '?')[:19]}, from "
            f"{entry.get('source') or 'unknown'}, {source_kind_label(entry.get('source_kind'))}, "
            f"confidence {entry.get('confidence', '?')})")


def _revision(row: dict) -> str:
    return f"  [revision {row['revision']}]" if row.get("revision") else ""


def _about(entry: dict) -> str:
    marks = f"; {profile_changes.guesses(entry)}" if entry.get("rivals") else ""
    return f"    why: {profile_changes.why(entry)}{'; unsure' if entry.get('unsure') else ''}{marks}{_revision(entry)}"


def cmd_profile_source(args) -> int:
    try:
        if ":" in args.name:
            return _identity_source(args)
        people = get_person_profile_store(args.character).to_dict()["people"]
        found = profile_changes.find(people, args.name)
        if found is None:
            print(f"No change '{args.name}': it was forgotten or never existed.", file=sys.stderr)
            return 1
        row = found[1]
        where, text, refused = profile_changes.resolve(args.character, row.get("event"))
    except (OSError, ValueError, KeyError) as e:
        print(f"Could not read the source: {e}", file=sys.stderr)
        return 1
    return _show_source(args.name, where, text, refused, row)


def _identity_source(args) -> int:
    state = get_identity_state(args.character).to_dict()
    where, text, refused, record = profile_changes.resolve_identity(args.character, state, args.name)
    return _show_source(args.name, where, text, refused, record)


def _show_source(name, where, text, refused, marked) -> int:
    if where is None:
        print(refused, file=sys.stderr)
        return 1
    print(f"{_one_line(name)} came from {_quoted(where)}{local_mark.label(marked)}")
    if text:
        print(" " * 16 + _indented(text))
    return 0


def _forget_person(character: str, person_id: str) -> int:
    if not person_id:
        print("Nothing forgotten: --forget needs --person ID.", file=sys.stderr)
        return 1
    try:
        done = forget_person.forget(character, person_id)
    except (OSError, ValueError, KeyError, sqlite3.Error) as e:
        print(f"Nothing forgotten: {e}", file=sys.stderr)
        return 1
    found, turns, kept, moments = (done[key] for key in ("found", "turns", "kept", "moments"))
    if not any(done.values()):
        print(f"No profile for {person_id}.", file=sys.stderr)
        return 1
    audit_log.note("memory.forgotten", "person profile", f"rows={int(found)} turns={turns}", "operator")
    print(f"Forgot the profile of {person_id}, its events and familiarity, {turns} conversation turn(s) "
          f"and {kept} kept passage(s). "
          "Facts, episodes, goals and inbox items are separate; backups keep theirs.")
    if moments:
        print(f"Also forgot {moments} moment(s) and open question(s) of hers about them.")
    return 0


def _refused_since(character, number) -> str:
    """The name of a refusal that is newer than this waiting permission, or ""."""
    for profile in get_person_profile_store(character).to_dict()["people"].values():
        row = next((w for w in profile.get("waiting", []) if w["id"] == number), None)
        if row and row["section"] == "consent_boundaries":
            held = profile["consent_boundaries"]
            name = profile_waiting.refused_as(held, row["key"])
            if name and str(held[name].get("recorded_at")) > str(row.get("recorded_at")):
                return name
    return ""


def cmd_profile_change(args, say=_say) -> int:
    try:
        # The panel shows the refusal and checks that it is the one he saw.
        if args.change == "accept" and not getattr(args, "yes", True):
            if name := _refused_since(args.character, args.name):
                say(f"Nothing changed: '{name}' was refused after this was asked. To allow it all the same, "
                    "repeat with --yes.", error=True)
                return 1
        store, person = get_person_profile_store(args.character), getattr(args, "person", None)
        seen = profile_owner.noted_waiting(store, args.name, person) if args.change == "accept" else None
        check = (lambda profile: profile_owner.check_waiting(profile, args.name, seen[2])) if seen else None
        found = store.decide(args.change, args.name, person, check)
    except (OSError, ValueError, KeyError) as e:
        say(f"Could not change the profile: {e}", error=True)
        return 1
    if not found:
        say(f"No waiting change '{args.name}'.", error=True)
        return 1
    audit_log.note("profile.changed", "waiting change", args.change, "operator")
    say(identity_owner.DONE[args.change])
    return 0


def cmd_profile_set(args, say=_say) -> int:
    unset = args.change == "unset"
    words = list(args.words)
    key = "" if args.what == "name" else words.pop(0) if words else ""
    if not args.person or len(words) != (0 if unset else 1):
        say("Use: profiles set --person ID (preference KEY VALUE | name VALUE | boundary KEY VALUE); "
            "unset takes no VALUE. Nothing was changed.", error=True)
        return 1
    try:
        store = get_person_profile_store(args.character)
        seen = None if args.if_revision is not None else profile_owner.noted(store, args.person, args.what, key)
        done, said = (profile_owner.unset_entry if unset else profile_owner.set_entry)(
            store, args.person, args.what, key, *words, reason=args.reason, expect=args.if_revision, seen=seen)
    except (OSError, ValueError, KeyError) as e:
        done, said = False, f"Could not change the profile: {e}"
    say(said, error=not done)
    return 0 if done else 1


def _add_profile_set_commands(changes):
    for name, text in (("set", "your own entry, in force at once"), ("unset", "take an entry away")):
        p = changes.add_parser(name, help=text)
        p.add_argument("--person", default=argparse.SUPPRESS)
        p.add_argument("--reason", default="", help="why, in one line")
        p.add_argument("--if-revision", type=int, metavar="N", help="only if the entry is still at N")
        p.add_argument("what", choices=tuple(profile_owner.SECTIONS))
        p.add_argument("words", nargs="*", help="KEY VALUE, or VALUE for a name")
        p.set_defaults(func=cmd_profile_set)


def cmd_profile_note(args) -> int:
    text = None if args.remove else args.text.strip()
    if text == "":
        print("Nothing changed: the new text is empty. To take the note away use --remove.", file=sys.stderr)
        return 1
    try:
        store, expect = get_person_profile_store(args.character), getattr(args, "if_revision", None)
        old = profile_notes.noted(store.to_dict()["people"], args.name)
        seen = profile_notes.held(old) if old and expect is None else None
        found = store.change_note(args.name, text, expect, seen)
    except (OSError, ValueError, KeyError) as e:
        print(f"Could not change the profile: {e}", file=sys.stderr)
        return 1
    if not found:
        print(f"No note '{args.name}'.", file=sys.stderr)
        return 1
    done = "removed" if text is None else "corrected"
    audit_log.note("profile.changed", "relationship note", done, "operator")
    source = "set by you" if str(old.get("source", "")).startswith("operator") else ""
    print(f"The note was {done}.{edits.replaced(old.get('note'), source, old.get('recorded_at'))}")
    return 0


def cmd_profiles(args) -> int:
    if getattr(args, "forget", False):
        return _forget_person(args.character, args.person)
    try:
        people = get_person_profile_store(args.character).to_dict()["people"]
    except (OSError, ValueError, KeyError) as e:
        print(f"Could not read the person profiles: {e}", file=sys.stderr)
        return 1
    if args.person:
        people = {pid: p for pid, p in people.items() if pid == args.person}
    if not people:
        print(f"No profile for {args.person}." if args.person else "No person profiles stored.")
        return 1 if args.person else 0
    for pid, profile in sorted(people.items()):
        print(f"{profile.get('display_name') or '(no display name)'}  [{pid}]")
        for line in relationship.described(profile):
            print(f"  {line}")
        for note in profile_notes.with_ids(pid, profile.get("relationship_notes", [])):
            print(f"{_profile_line('note', note.get('note'), note)}{_revision(note)}  [note {note['id']}]")
        for section, label in (("preferences", "preference"), ("consent_boundaries", "consent")):
            for key, entry in sorted(profile.get(section, {}).items()):
                print(_profile_line(f"{label} {key}", entry.get("value"), entry))
                print(_one_line(_about(entry)))
        for row in profile.get("waiting", []):
            label = profile_waiting.label(row["section"], row["key"])
            print(_profile_line(f"waiting {row['id']}, {label}", row.get("value"), row))
        for row in profile.get("changes", [])[-10:]:
            print(_one_line(f"  change {row['id']}: {profile_waiting.label(row['section'], row['key'])}: "
                            f"{row['old']} -> {row['new']}  ({row['at'][:19]}, by {row['who']}; why: {row['why']})"))
        for name, past in sorted(profile.get("history", {}).items()):
            section, _, key = name.partition(":")
            for row in past:
                print(_profile_line(f"earlier {profile_waiting.label(section, key)}", row.get("value"), row))
    return 0


def _opinion_line(row) -> str:
    why = f"; why: {row['reasoning']}" if row.get("reasoning") else ""
    who = "set by you" if row.get("by") == opinion_rules.OWNER else "hers"
    return (f"{row.get('opinion')}  ({str(row.get('updated_at') or '?')[:19]}{why})"
            f"  [{opinion_rules.kind_of(row)}, {who}, source: {row.get('basis') or 'none'}]")


def _numbered(state, field, name) -> str:
    return _revision({"revision": opinion_rules.revision(state, field, name)})


def _listed_line(state, field, value) -> str:
    row = opinion_rules.provenance_of(state, field, value)
    return (f"  {value}  ({str(row['at'] or 'unknown')[:19]}; why: {row['why']})"
            f"  [{row['who']}, source: {row['basis']}]{_numbered(state, field[:-1], value)}")


def cmd_identity_change(args) -> int:
    field = getattr(args, "field", None) or "opinion"
    text = getattr(args, "text_option", None) or getattr(args, "text", None) or ""
    expect = getattr(args, "if_revision", None)
    try:
        if expect is None:
            expect = identity_owner.noted(args.character, args.change, args.name, field)
        done, said = identity_owner.change(
            args.character, args.change, args.name, field=field, text=text,
            reason=args.reason, kind=getattr(args, "kind", ""), expect=expect)
    except (OSError, ValueError) as e:
        done, said = False, f"Could not change the identity: {e}"
    print(said, file=sys.stdout if done else sys.stderr)
    return 0 if done else 1


def _add_identity_commands(sub):
    parser = sub.add_parser("identity", help="her interests, dislikes, opinions and notes; correct them")
    parser.set_defaults(func=cmd_identity)
    actions = parser.add_subparsers(dest="change")
    for name, text in (("correct", "replace the wording"), ("remove", "take it away"),
                       ("accept", "put a waiting change in force"), ("decline", "drop a waiting change")):
        p = actions.add_parser(name, help=text)
        p.add_argument("name", help="waiting change id" if name in ("accept", "decline")
                       else "topic, value or note id")
        if name == "correct":
            p.add_argument("text", nargs="?", help="the new wording")
            p.add_argument("--text", dest="text_option", metavar="T", help="the new wording")
            p.add_argument("--kind", choices=opinion_rules.KINDS, default="")
        if name in identity_owner.NEEDS_REASON:
            for field in identity_owner.FIELDS:
                p.add_argument(f"--{field}", dest="field", action="store_const", const=field)
            p.add_argument("--field", dest="field", choices=("opinion", *identity_owner.FIELDS, "note"))
            _add_if_revision(actions, (name,))
        p.add_argument("--reason", default="", required=name in identity_owner.NEEDS_REASON)
        p.set_defaults(func=cmd_identity_change)


def cmd_identity(args) -> int:
    try:
        state = get_identity_state(args.character).to_dict()
    except (OSError, ValueError) as e:
        print(f"Could not read the identity: {e}", file=sys.stderr)
        return 1
    print(f"identity: {args.character}, revision {state['revision']}")
    for row in state.get("waiting", []):
        print(f"waiting {row['id']}, on {row['topic']}: {_opinion_line(row)}")
    for field in ("interests", "dislikes"):
        print(f"{field}: {', '.join(state[field]) or 'none'}")
        for value in state[field]:
            print(_listed_line(state, field, value))
    for topic, data in state["opinions"].items():
        print(f"opinion {topic}: {_opinion_line(data)}{_numbered(state, 'opinion', topic)}")
    for number, row in identity_notes.with_ids(state["relationship_notes"]):
        who = ", set by you" if row.get("by") == opinion_rules.OWNER else ""
        print(f"note: {row.get('note')}  ({str(row.get('timestamp') or '?')[:19]}{who})  [note {number}]"
              f"{_numbered(state, 'note', number)}")
    goals = [row for row in state["goals"] if isinstance(row, dict)]
    if goals:
        active = sum(row.get("status") == "active" for row in goals)
        print(f"legacy goals: {active} active, {len(goals) - active} other (goals now live in goals.json)")
    return 0


def _baseline(character: str) -> dict:
    """The traits SetupPersonality sets, without building the agent and its state."""
    from types import SimpleNamespace

    from agents.baseAgent import BaseCharacter
    from agents.sarah import SarahAgent
    from modules.personalityModule import PersonalityModule
    from modules.soul.mental_state.mental_state import MentalState

    stand_in = SimpleNamespace(personalityModule=PersonalityModule(),
                               soul=SimpleNamespace(mental_state=MentalState()))
    (SarahAgent if character == "sarah" else BaseCharacter).SetupPersonality(stand_in)
    return {trait: getattr(stand_in.personalityModule, trait)
            for trait in personality_growth.TRAITS}


def growth_store():
    """For scripts/long_run.py: operator code hands the store on, nothing else imports it."""
    return personality_growth


def _trait_values(data: dict, baseline: dict) -> list:
    """(trait, baseline, shift, current) for each trait."""
    return [(trait, baseline[trait], shift, max(0, min(100, baseline[trait] + shift)))
            for trait in personality_growth.TRAITS
            for shift in [data["shifts"].get(trait, 0.0)]]


def _personality(character: str) -> tuple:
    """(stored changes, a row per trait)."""
    data = personality_growth.read(character)
    return data, _trait_values(data, _baseline(character))


def _print_personality(character: str) -> None:
    data, traits = _personality(character)
    print(f"personality: {character}, {'frozen' if data['frozen'] else 'not frozen'}")
    print(f"limits: {personality_growth.STEP} a step, {personality_growth.DAILY_LIMIT} a day, "
          f"{personality_growth.TOTAL_LIMIT} in all from the baseline (per trait, of 100)")
    for trait, base, shift, current in traits:
        print(f"{trait:8} baseline {base}  shift {shift:+.2f}  current {current:.2f}")
    print("last changes, newest first:" if data["history"] else "no changes yet")
    for row in reversed(data["history"][-10:]):
        change = f"{row['trait']} {row['delta']:+.3f}" if row["trait"] else "all"
        print(f"  {row['id']:4}  {row['at']}  {change}  {_quoted(row['why'])}"
              f"{'  (undone)' if row['undone'] else ''}")


def _change_personality(args, say) -> int:
    if args.action == "undo":
        if args.id is None:
            say("Give the id of the change to undo.", error=True)
            return 1
        if refused := personality_growth.undo(args.character, args.id):
            say(f"Not undone: {refused}.", error=True)
            return 1
        say(f"Undid change {args.id}.")
    elif args.action == "reset":
        if not args.yes:
            say("Would return every shift to 0 and keep the history. Run again with --yes.")
            return 0
        personality_growth.reset(args.character)
        say("Every shift is back to 0.")
    else:
        personality_growth.set_frozen(args.character, args.action == "freeze")
        say(f"Personality growth {'frozen' if args.action == 'freeze' else 'unfrozen'}.")
    return 0


def cmd_personality(args, say=_say) -> int:
    try:
        if args.action:
            return _change_personality(args, say)
        _print_personality(args.character)
    except (OSError, ValueError) as e:
        say(f"Could not use the personality store: {e}", error=True)
        return 1
    return 0


def _screen_status() -> str:
    until = screen_grant.expires_at()
    if until is None:
        line = "no grant, nothing is captured (grant: sarah_ctl.py screen grant --hours N)"
    elif until <= datetime.now():
        line = f"grant expired at {until:%Y-%m-%d %H:%M}, nothing is captured"
    else:
        line = f"granted until {until:%Y-%m-%d %H:%M}"
    if LLMClient.from_node_config().route != "local":
        line += "; the reasoning model is not local, so the screen is not captured anyway"
    return line


SKIP_NOTE = ("Captures are skipped while an excluded application has a window that is not minimized, "
             "or when that cannot be checked (list: sarah_ctl.py screen exclusions).")


def _screen_exclusions(args) -> int:
    try:
        if args.action == "exclude":
            print(f"Excluded: {screen_exclusions.exclude(args.app)}")
        elif args.action == "allow":
            print(f"Allowed: {screen_exclusions.allow(args.app)}")
        else:
            added, allowed = screen_exclusions.operator_lists()
            print("Excluded (matched anywhere in a window's class or name, any case):")
            for term in screen_exclusions.effective_terms():
                print(f"  {term}{' (default)' if term in screen_exclusions.DEFAULT_EXCLUDED else ''}")
            for term in allowed:
                default = "default, " if term in screen_exclusions.DEFAULT_EXCLUDED else ""
                print(f"  {term} ({default}allowed: not excluded)")
    except (OSError, ValueError) as e:
        print(f"Exclusion list not {'read' if args.action == 'exclusions' else 'changed'}: {e}.",
              file=sys.stderr)
        return 1
    return 0


def cmd_screen(args) -> int:
    if (args.action in ("exclude", "allow")) != (args.app is not None):
        print("exclude and allow take one application name; the other actions take none.", file=sys.stderr)
        return 1
    if args.action in ("exclude", "allow", "exclusions"):
        return _screen_exclusions(args)
    if args.action == "grant":
        try:
            until = screen_grant.grant(args.hours)
        except ValueError as e:
            print(f"Not granted: {e}.", file=sys.stderr)
            return 1
        except OSError as e:
            print(f"Not granted: could not save the grant ({e}).", file=sys.stderr)
            return 1
        print(f"Screen capture granted until {until:%Y-%m-%d %H:%M}, only for a local reasoning model. "
              "Revoke with: sarah_ctl.py screen revoke")
        print(SKIP_NOTE)
    elif args.action == "revoke":
        print("Screen grant revoked." if screen_grant.end("revoked by the operator")
              else "There was no screen grant.")
    else:
        print(f"screen: {_screen_status()}")
        print(SKIP_NOTE)
    return 0


def cmd_expire(args) -> int:
    if args.older_than < 1:
        print("Nothing expired: --older-than must be 1 day or more.", file=sys.stderr)
        return 1
    cutoff = (datetime.now() - timedelta(days=args.older_than)).isoformat(timespec="microseconds")
    reason = f"expired: older than {args.older_than} days"
    try:
        counts = {
            "finished proposals": _store(args.character).remove_finished(cutoff, apply=args.yes),
            "episodes": get_episodic_store(args.character).forget_before(cutoff, reason, apply=args.yes),
            "old fact revisions": get_semantic_store(args.character).forget_old_revisions(
                cutoff, reason, apply=args.yes),
        }
    except (ValueError, OSError, sqlite3.Error) as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    if args.yes:
        for kind in ("episodes", "old fact revisions"):
            if counts[kind]:
                forget_record.note(args.character, "expiry", ident=f"{kind.split()[-1]} {cutoff}")
    what = ", ".join(f"{count} {name}" for name, count in counts.items())
    if not args.yes:
        print(f"Older than {args.older_than} days: {what}. Nothing changed; add --yes to expire them.")
        return 0
    audit_log.note("memory.expired", "expire", " ".join(f"{name.replace(' ', '_')}={count}"
                                                        for name, count in counts.items()), "operator")
    print(f"Expired {what}. Erased text keeps a tombstone; active facts, goals, open proposals "
          "and backups are untouched.")
    return 0


def cmd_forget_conversation(args) -> int:
    try:
        count = forget_conversation(args.character, args.person)
        if count:
            forget_record.note(args.character, "conversation", ident=args.person)
    except (ValueError, OSError) as e:
        print(f"Nothing forgotten: {e}", file=sys.stderr)
        return 1
    if count:
        audit_log.note("memory.forgotten", "conversation", f"rows={count}", "operator")
    print(f"Forgot {count} conversation turn(s).")
    return 0


def cmd_backup(args) -> int:
    try:
        path = backup.create_backup(args.to)
    except (ValueError, OSError, sqlite3.Error) as e:
        print(f"Backup failed: {e}", file=sys.stderr)
        return 1
    count = len(json.loads((path / backup.MANIFEST).read_text(encoding="utf-8"))["files"])
    print(f"Backed up {count} file(s) to {path}")
    return 0


def _listed(path) -> tuple[datetime, str, str]:
    """(when, automatic or by hand, good or failed) of one folder in <root>/backups."""
    if auto_backup.is_auto(path.name):
        passed = path in auto_backup.good(path.parent)
        return auto_backup.made_at(path), "automatic", "good" if passed else "failed"
    state = "failed" if backup.verify_backup(path) else "good"
    if backup.is_stamped(path.name):
        return auto_backup.made_at(path), "by hand", state
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc), "by hand", state


def cmd_backups(args) -> int:
    folder = auto_backup.folder()
    try:
        paths = [p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()
                 and not p.name.startswith(".") and not p.name.endswith(".partial")] \
            if folder.is_dir() else []
        rows = sorted((*_listed(p), auto_backup.size_of(p), p.name) for p in paths)
    except OSError as e:
        print(f"Cannot list the backups: {e}", file=sys.stderr)
        return 1
    for when, kind, state, size, name in rows:
        print(f"{when.astimezone():%Y-%m-%d %H:%M}  {size / 2 ** 20:8.1f} MB  {kind:9}  "
              f"{state:6}  {_one_line(name)}")
    if not rows:
        print(f"No backups in {folder}")
    return 0


def cmd_backup_copy(args) -> int:
    try:
        if args.off:
            auto_backup.set_copy(None)
            print("No second copy is made any more. Copies already there stay.")
        elif args.path:
            dest = auto_backup.set_copy(args.path, args.same_disk)
            print(f"Every good automatic backup will also be copied to {dest}")
        else:
            wanted = auto_backup.settings().get("copy")
            print(f"Second copy: {wanted['path']}" if wanted else "Second copy: not set")
    except (OSError, ValueError) as e:
        print(f"Not set: {e}", file=sys.stderr)
        return 1
    return 0


def cmd_auto_backup(args) -> int:
    try:
        auto_backup.change(enabled=args.action == "on")
        audit_log.note("setting.changed", "automatic backups", args.action)
    except (OSError, ValueError) as e:
        print(f"Not changed: {e}", file=sys.stderr)
        return 1
    print(f"Automatic daily backups are {args.action}.")
    return 0


def cmd_prune_backups(args) -> int:
    try:
        removed = backup.prune_backups(args.keep)
    except (ValueError, OSError) as e:
        print(f"Nothing pruned: {e}", file=sys.stderr)
        return 1
    for path in removed:
        print(f"Removed {path}")
    print(f"Removed {len(removed)} backup(s), kept the newest {args.keep}. Backups made with --to are never touched.")
    return 0


def cmd_verify_backup(args) -> int:
    problems = backup.verify_backup(args.dir)
    print("\n".join(problems) or "OK")
    if problems or not args.drill:
        return 1 if problems else 0
    try:
        passed, report = restore_drill.run(args.dir)
    except (ValueError, OSError) as e:
        passed, report = False, str(e)
    print(report)
    print(f"Restore drill: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


def cmd_restore(args) -> int:
    if not args.yes:
        print(f"Would verify {args.dir}, move the current state aside and restore the backup. "
              "Nothing was changed; add --yes to do it.")
        return 1
    code, daemon, _ = _daemon_status()
    if code != 1:
        print(f"Refused: stop the daemon first (daemon: {daemon}).", file=sys.stderr)
        return 1
    try:
        with daemon_lock():
            aside = backup.restore_backup(args.dir, say=print)
    except StateBusy as e:
        print(f"Refused: {e}; stop the daemon first.", file=sys.stderr)
        return 1
    except (ValueError, OSError) as e:
        print(f"Restore failed: {e}", file=sys.stderr)
        return 1
    print(f"Restored {args.dir}. The previous state was moved to {aside}")
    return 0


async def _run(args, say=_say) -> int:
    if _from_a_worker(say):
        return 1
    store = _store(args.character)
    entry = store.get(args.proposal_id)
    if entry is None:
        say(f"No action proposal with id '{args.proposal_id}'.", error=True)
        return 1
    tool = entry["tool"]

    if refused := operator_stop.refusal():
        say(refused, error=True)
        return 1

    if "timeout_s" in entry["args"]:
        say("Refused: 'timeout_s' is reserved by the executor.", error=True)
        return 1

    # Atomic single-use gate: present + approved + unexpired + exact tool/args
    # match, consumed in the same locked step. A refusal here is a clear,
    # operator-facing message and nothing is executed.
    for said in uncertain.settle(store):
        say(said)
    consumed = store.validate_and_consume(args.proposal_id, tool, entry["args"])
    if "error" in consumed:
        say(consumed["error"], error=True)
        return 1
    # From here the proposal IS consumed. Whether the run succeeds or fails it
    # can never be executed again from this id.

    register_all_tools()
    try:
        # The proposal's own caller, as when it was filed: their memory stays theirs (#82).
        with character_scope(args.character, entry.get("person_id")), \
                local_mark.scope(True, entry.get(local_mark.FIELD) is True):
            with profile_changes.from_proposal(entry):
                result = await executor.execute(tool, **entry["args"])
    except ToolTimeout as e:
        store.release(args.proposal_id, running=True)
        say(e, error=True)
        return 2
    except Exception as e:  # noqa: BLE001 - report any executor failure
        err = f"Error executing {tool}: {e!s}"
        recorded = store.record_outcome(args.proposal_id, err[:4000], success=False)
        _interpret(recorded, args.character, say)
        say(err, error=True)
        return 2

    result_text = result if isinstance(result, str) else str(result)
    success = not result_text.startswith(("Error", operator_stop.PREFIX))
    if uncertain.cut_off(result_text):
        store.release(args.proposal_id)
        say(result_text + uncertain.LINES["cut_off"], error=True)
        return 2
    recorded = await postconditions.record_verified(
        store, args.proposal_id, tool, entry["args"], result_text, success,
        lambda done: _interpret(done, args.character, say))

    contradicted = (recorded or {}).get("verification") == postconditions.CONTRADICTED
    say(f"Executed {args.proposal_id} ({tool}) - "
        f"{'NO EFFECT' if contradicted else 'success' if success else 'FAILED'}.")
    say(result_text)
    say(postconditions.verdict_line((recorded or {}).get("verification")))
    return 0 if success else 2


def _interpret(recorded, character_id: str, say=_say) -> None:
    """Feed the outcome into the same interpreter the orchestrator uses, so an
    operator-approved run lands in Sarah's experience (journal + safe goal
    transitions) exactly like an in-process run.

    Agent-less here on purpose: no live Soul/mental_state exists in a one-shot
    CLI, so the fixed mood nudge is skipped while all journal/goal bookkeeping
    still happens - the interpreter's documented agent-less design. Any failure
    inside is logged and swallowed; the tool result above is unaffected.
    """
    if recorded is None:
        return
    try:
        from modules.soul.experience.outcome_interpreter import interpret_outcome
        summary = interpret_outcome(recorded, mental_state=None,
                                   character_id=character_id)
        if summary.get("journaled"):
            what = "Rejection" if recorded.get("status") == "rejected" else "Outcome"
            say(f"{what} recorded in the reflection journal.")
    except Exception as e:  # noqa: BLE001 - interpretation must never break the CLI
        say(f"Warning: outcome interpretation failed: {e}", error=True)


def _add_proposal_commands(sub):
    p = sub.add_parser("pending", help="list proposals awaiting a decision")
    p.add_argument("--limit", type=int, default=PROPOSAL_LIST_LIMIT)
    p.set_defaults(func=cmd_pending)

    p = sub.add_parser("show", help="show one proposal in full, including raw args")
    p.add_argument("proposal_id")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("try", help="run a proposed command once in a sandbox; the real system is not touched")
    p.add_argument("proposal_id")
    p.set_defaults(func=cmd_try)

    p = sub.add_parser("approve", help="approve a proposed action (does not run it)")
    p.add_argument("proposal_id")
    p.add_argument("--note", default="", help="operator decision note (audited)")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("reject", help="reject a proposed action (terminal)")
    p.add_argument("proposal_id")
    p.add_argument("--note", default="", help="operator decision note (audited)")
    p.set_defaults(func=cmd_reject)

    p = sub.add_parser("run", help="execute an approved proposal, exactly once")
    p.add_argument("proposal_id")
    p.set_defaults(func="run")

    p = sub.add_parser("resolve", help="record what an interrupted action really did (does not run it)")
    p.add_argument("proposal_id")
    p.add_argument("result", choices=("succeeded", "failed"))
    p.add_argument("--note", default="", help="what you checked (audited)")
    p.set_defaults(func=cmd_resolve)


def _add_stop_commands(sub):
    p = sub.add_parser("stop", help="halt tool and autonomous model activity on this node")
    p.add_argument("--reason", default="no reason given")
    p.set_defaults(func=cmd_stop)

    sub.add_parser("resume", help="clear the operator stop").set_defaults(func=cmd_resume)
    sub.add_parser("stop-status", help="show the stop latch").set_defaults(func=cmd_stop_status)

    p = sub.add_parser("ollama-key", help="save the Ollama Cloud key (hidden prompt, or a file)")
    p.add_argument("--file", help="a file holding only the key, or NAME=KEY")
    p.add_argument("--forget", action="store_true", help="delete the saved key")
    p.set_defaults(func=cmd_ollama_key)

    p = sub.add_parser("screen", help="grant, revoke or show screen capture consent and exclusions")
    p.add_argument("action", choices=("grant", "revoke", "status", "exclude", "allow", "exclusions"))
    p.add_argument("app", nargs="?", help="application name, for exclude and allow")
    p.add_argument("--hours", type=int, default=screen_grant.DEFAULT_HOURS,
                   help=f"grant length, 1 to {screen_grant.MAX_HOURS} (default {screen_grant.DEFAULT_HOURS})")
    p.set_defaults(func=cmd_screen)


def cmd_web(args) -> int:
    if args.action != "search":
        print(f"Ollama key: {'saved' if ollama_key.read() else 'none (sarah_ctl.py ollama-key)'}")
        print(f"look-ups today: {usage.searches_today('web')} asked, {usage.searches_today('web alone')} alone")
        print(f"looking things up alone: {'on' if web_tools.alone_allowed() else 'off'}")
        return 0
    query = " ".join(args.words)
    if refused := operator_stop.refusal():
        print(refused, file=sys.stderr)
        return 1
    try:
        rows = web_search.search(query)
    except web_search.SearchError as error:
        print(str(error).removeprefix("Error: "), file=sys.stderr)
        return 1
    for row in rows:
        _say(f"{row['title']}\n  {row['url']}\n  {_indented(row['text'])}")
    if not rows:
        print("nothing found")
    return 0


def _add_web_commands(sub):
    p = sub.add_parser("web", help="her web look-ups: status, or search yourself")
    p.set_defaults(func=cmd_web, action="status")
    actions = p.add_subparsers(dest="action")
    actions.add_parser("status", help="key, look-ups today, alone on or off")
    actions.add_parser("search", help="search the web with your key").add_argument("words", nargs="+")


def cmd_me(args) -> int:
    try:
        lines = me.recent(args.character) if args.changes else me.page(args.character)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Could not read it: {e}", file=sys.stderr)
        return 1
    print("\n".join(_one_line(line) for line in lines))
    return 0


def _add_profile_commands(sub):
    p = sub.add_parser("me", help="who she is and who you are to her, on one page")
    p.add_argument("--changes", action="store_true", help="the last 30 changes")
    p.set_defaults(func=cmd_me)
    p = sub.add_parser("profiles", help="what Sarah holds about each person, with where it came from")
    p.add_argument("--person", help="only this person id, e.g. local:operator")
    p.add_argument("--forget", action="store_true",
                   help="erase that person's profile, events, familiarity and conversation (irreversible)")
    p.set_defaults(func=cmd_profiles)
    changes = p.add_subparsers(dest="change")
    for name, text in (("accept", "put a waiting change in force"), ("decline", "drop a waiting change")):
        change = changes.add_parser(name, help=text)
        change.add_argument("name", help="waiting change id")
        change.add_argument("--yes", action="store_true", help="also when it was refused since")
        change.set_defaults(func=cmd_profile_change)
    _add_profile_set_commands(changes)
    source = changes.add_parser("source", help="the event one change came from")
    source.add_argument("name", help="change id, or opinion:TOPIC, interest:VALUE, dislike:VALUE")
    source.set_defaults(func=cmd_profile_source)
    note = changes.add_parser("note", help="correct or remove one relationship note")
    note.add_argument("name", help="note id, as `profiles` lists it")
    how = note.add_mutually_exclusive_group(required=True)
    how.add_argument("--text", help="what the note should say instead")
    how.add_argument("--remove", action="store_true", help="take the note away")
    note.add_argument("--if-revision", type=int, metavar="N", help="only if the note is still at N")
    note.set_defaults(func=cmd_profile_note)


def _add_memory_commands(sub):
    p = sub.add_parser("remember", help="save your own words without asking: on, off or status")
    p.add_argument("action", choices=("on", "off", "status"))
    p.set_defaults(func=cmd_remember)

    p = sub.add_parser("facts", help="list stored facts")
    p.add_argument("--topic")
    p.add_argument("--history", action="store_true",
                   help="include superseded, retracted and forgotten rows")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_facts)

    p = sub.add_parser("contradictions", help="stated facts that she also inferred otherwise")
    p.set_defaults(func=cmd_contradictions)
    s = p.add_subparsers(dest="action").add_parser("settle", help="decide one; history is kept")
    s.add_argument("fact_id", type=int, help="the standing fact's id")
    s.add_argument("--keep", required=True, choices=("stated", "inferred"))
    s.add_argument("--reason", required=True)
    s.set_defaults(func=cmd_settle)

    p = sub.add_parser("journal", help="list her reflection journal, newest first")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_journal)

    p = sub.add_parser("dispute", help="mark a journal entry inaccurate (it is kept, not erased)")
    p.add_argument("entry_id")
    p.add_argument("--note", required=True, help="what was wrong")
    p.set_defaults(func=cmd_dispute)

    p = sub.add_parser("episodes", help="list stored episodes, newest first")
    p.add_argument("what", nargs="?", choices=["source"],
                   help="source ID: show the original passage behind one episode")
    p.add_argument("episode_id", nargs="?", type=int)
    p.add_argument("--query")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--since", metavar="YYYY-MM-DD", help="from this local day")
    p.add_argument("--until", metavar="YYYY-MM-DD", help="up to and including this local day")
    p.add_argument("--kind")
    p.add_argument("--person", help="only this person id, e.g. local:operator")
    p.add_argument("--goal", help="only episodes linked to this goal id")
    p.add_argument("--project", help="only this project's episodes")
    p.set_defaults(func=cmd_episodes)

    p = sub.add_parser("forget-fact", help="erase a stored fact (irreversible)")
    p.add_argument("fact_id", type=int)
    p.add_argument("--reason", required=True)
    p.add_argument("--whole-topic", action="store_true",
                   help="also erase every revision of this topic for the same person scope")
    p.add_argument("--everywhere", action="store_true",
                   help="also rewrite your goals and inbox items that quote it (asks first)")
    p.add_argument("--yes", action="store_true", help="with --everywhere, do not ask")
    p.set_defaults(func=cmd_forget_fact)

    p = sub.add_parser("forget-episode", help="erase a stored episode (irreversible)")
    p.add_argument("episode_id", type=int)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_forget_episode)

    _add_identity_commands(sub)
    p = sub.add_parser("personality", help="how her experiences shifted her; undo, freeze, reset")
    p.add_argument("action", nargs="?", choices=("undo", "freeze", "unfreeze", "reset"))
    p.add_argument("id", nargs="?", type=int, help="the change to undo")
    p.add_argument("--yes", action="store_true", help="really reset")
    p.set_defaults(func=cmd_personality)

    p = sub.add_parser("world", help="her simulated home: activity, reason, objects, history")
    p.add_argument("action", nargs="?", choices=("pause", "resume", "ask"))
    p.add_argument("name", nargs="*", help="with ask: an action of her home")
    p.set_defaults(func=cmd_world)

    _add_profile_commands(sub)

    p = sub.add_parser("expire", help="forget memories and finished proposals older than N days")
    p.add_argument("--older-than", type=int, required=True, metavar="DAYS")
    p.add_argument("--yes", action="store_true", help="really expire them (default: only count)")
    p.set_defaults(func=cmd_expire)

    p = sub.add_parser("forget-conversation", help="erase recent conversation turns (irreversible)")
    p.add_argument("--person", help="only this caller, e.g. local:operator (default: everyone)")
    p.set_defaults(func=cmd_forget_conversation)


def cmd_mood(args) -> int:
    try:
        if args.mood == "set":
            expect = args.if_revision
            if expect is None:
                expect = mood_owner.revision(args.character, args.name)
            done, said = mood_owner.set_value(args.character, args.name, args.value, args.reason, expect)
            print(said, file=sys.stdout if done else sys.stderr)
            return 0 if done else 1
        print("\n".join(mood_owner.view(args.character)))
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Could not {'change' if args.mood else 'read'} the mood: {e}", file=sys.stderr)
        return 1
    return 0


def _add_mood_commands(sub):
    p = sub.add_parser("mood", help="her needs and drives in words; correct one")
    p.set_defaults(func=cmd_mood)
    change = p.add_subparsers(dest="mood").add_parser("set", help="correct one value, from 0 to 1")
    change.add_argument("name")
    change.add_argument("value", type=float)
    change.add_argument("--reason", required=True)
    change.add_argument("--if-revision", type=int, metavar="N", help="only if unchanged since revision N")


def cmd_lessons(args) -> int:
    try:
        if args.action:
            if not args.tool:
                print("Usage: sarah_ctl lessons forget TOOL [SUBJECT]", file=sys.stderr)
                return 2
            removed = lessons.forget(args.character, args.tool, args.subject)
            if removed:
                audit_log.note("memory.forgotten", "lessons", f"subjects={removed}", "operator")
            print(f"Forgot {removed} subject(s).")
            return 0 if removed else 1
        lines = lessons.listing(args.character)
    except (OSError, ValueError) as e:
        print(f"Could not use the lessons: {e}", file=sys.stderr)
        return 1
    print("\\n".join(lines) or "No checked experience yet.")
    return 0


def _add_lesson_commands(sub):
    p = sub.add_parser("lessons", help="what checked actions taught her; forget TOOL [SUBJECT]")
    p.add_argument("action", nargs="?", choices=("forget",))
    p.add_argument("tool", nargs="?")
    p.add_argument("subject", nargs="?")
    p.set_defaults(func=cmd_lessons)


def cmd_upgrade(args) -> int:
    from modules import upgrade

    good, lines = upgrade.check_report()
    print("\n".join(lines))
    return 0 if good else 1


def _add_upgrade_command(sub):
    p = sub.add_parser("upgrade", help="what the next start will do to the saved state (read-only)")
    p.add_argument("--check", action="store_true", required=True,
                   help="list the stores, their versions, what will be added and any problem")
    p.set_defaults(func=cmd_upgrade)


def cmd_snapshot(args) -> int:
    try:
        return args.snapshot_func(args)
    except (snapshot.Refused, StateBusy, OSError, ValueError) as e:
        print(f"Refused: {' '.join(str(e).split())}", file=sys.stderr)
        return 1


def _snapshot_export(args) -> int:
    manifest = snapshot_actions.export(args.file, personality_growth, args.without)
    print(f"Wrote {args.file} ({', '.join(manifest['parts'])}). It is not encrypted: keep it private.")
    for row in manifest["left_out"]:
        print(f"  left out: {row['name']} ({row['why']})")
    return 0


def _snapshot_show(args) -> int:
    with snapshot_actions.opened(args.file, personality_growth) as (manifest, _):
        print("\n".join(snapshot_actions.described(manifest)))
    return 0


def _snapshot_kept(args) -> int:
    print(snapshot_kept.remove(args.remove) if args.remove is not None else "\n".join(snapshot_kept.lines()))
    return 0


def _snapshot_import(args) -> int:
    code, daemon, _ = _daemon_status()
    if code != 1:
        raise snapshot.Refused(f"stop the daemon first (daemon: {daemon})")
    done = snapshot_install.install(args.file, personality_growth, replace=args.replace)
    print(f"Imported {args.file}. Goals of her own are paused; nothing is approved.")
    if done["forgotten"]:
        print(f"Applied {done['forgotten']} forgetting(s) made here: what you told her to forget stays forgotten.")
    if done["backup"]:
        print(f"The state before is backed up in {done['backup']}")
    if done["previous"]:
        print(f"The folder it was moved to: {done['previous']}")
    return 0


def _add_snapshot_commands(sub):
    p = sub.add_parser("snapshot", help="one checked file of who she is, without secrets")
    actions = p.add_subparsers(dest="snapshot_command", required=True)
    bring = actions.add_parser("import", help="take FILE into this installation; daemon stopped")
    bring.add_argument("file", metavar="FILE")
    bring.add_argument("--replace", action="store_true",
                       help="replace the data here, after a checked backup of it")
    bring.set_defaults(func=cmd_snapshot, snapshot_func=_snapshot_import)
    show = actions.add_parser("show", help="check FILE and say what it holds; changes nothing")
    show.add_argument("file", metavar="FILE")
    show.set_defaults(func=cmd_snapshot, snapshot_func=_snapshot_show)
    export = actions.add_parser("export", help="write FILE; never replaces one")
    export.add_argument("file", metavar="FILE")
    export.add_argument("--without", action="append", default=[], metavar="PART",
                        help="memories, people, home, ... (repeat or separate with commas)")
    export.set_defaults(func=cmd_snapshot, snapshot_func=_snapshot_export)
    kept = actions.add_parser("kept", help="folders from before an import, with age and size")
    kept.add_argument("--remove", metavar="NAME", help="delete this one (irreversible)")
    kept.set_defaults(func=cmd_snapshot, snapshot_func=_snapshot_kept)


def _add_backup_commands(sub):
    p = sub.add_parser("backup", help="copy the state root, without secrets, to a private directory")
    p.add_argument("--to", metavar="DIR", help="new or empty directory (default: <root>/backups/<time>)")
    p.set_defaults(func=cmd_backup)

    sub.add_parser("backups", help="list the backups in <root>/backups").set_defaults(func=cmd_backups)

    p = sub.add_parser("backup-copy", help="copy each automatic backup to a folder on another disk")
    p.add_argument("path", nargs="?", metavar="PATH", help="an existing folder; omit to show the setting")
    p.add_argument("--off", action="store_true", help="stop making the second copy")
    p.add_argument("--same-disk", action="store_true", help="allow a folder on the same disk")
    p.set_defaults(func=cmd_backup_copy)

    p = sub.add_parser("auto-backup", help="turn the daemon's daily backup off or on (default: on)")
    p.add_argument("action", choices=("on", "off"))
    p.set_defaults(func=cmd_auto_backup)

    p = sub.add_parser("prune-backups", help="delete all but the newest N backups in <root>/backups")
    p.add_argument("--keep", type=int, required=True, metavar="N")
    p.set_defaults(func=cmd_prune_backups)

    p = sub.add_parser("verify-backup", help="check a backup against its manifest")
    p.add_argument("dir")
    p.add_argument("--drill", action="store_true",
                   help="also restore into a scratch copy, load every store and remove it")
    p.set_defaults(func=cmd_verify_backup)

    p = sub.add_parser("restore", help="replace the state with a backup (daemon must be stopped)")
    p.add_argument("dir")
    p.add_argument("--yes", action="store_true", help="really do it")
    p.set_defaults(func=cmd_restore)


def cmd_quiet(args) -> int:
    wanted = {"add": 3, "list": 0, "remove": 1, "clear": 0}[args.action]
    if len(args.values) != wanted:
        print("Use: quiet add mon-fri 22:00 07:00 | quiet list | quiet remove N | quiet clear",
              file=sys.stderr)
        return 1
    try:
        if args.action == "add":
            print(f"Added: {quiet_hours.describe(quiet_hours.add(*args.values))} (local time).")
        elif args.action == "remove":
            print(f"Removed: {quiet_hours.describe(quiet_hours.remove(int(args.values[0])))}")
        elif args.action == "clear":
            quiet_hours.clear()
            print("No quiet periods are set.")
        else:
            _print_quiet()
    except (OSError, ValueError) as e:
        print(f"Quiet hours unchanged: {e}", file=sys.stderr)
        return 1
    return 0


def _print_quiet() -> None:
    try:
        periods = quiet_hours.load()["periods"]
    except (OSError, ValueError) as e:
        raise ValueError(f"{quiet_hours.UNREADABLE}, so it counts as quiet ({e}); "
                         "`sarah_ctl.py quiet clear` removes it") from None
    for number, period in enumerate(periods, 1):
        print(f"{number}. {quiet_hours.describe(period)}")
    if not periods:
        print("No quiet periods are set.")
    print(f"now: {quiet_hours.quiet() or 'not quiet'}")


def cmd_focus(args) -> int:
    try:
        if args.action == "on":
            until = quiet_hours.focus_on(args.hours, mode=args.mode)
            label = quiet_hours.MODES[args.mode]["label"].capitalize()
            print(f"{label} on until {until:%Y-%m-%d %H:%M}. To end it: sarah_ctl.py focus off")
        else:
            print("Focus is off." if quiet_hours.focus_off() else "Focus was not on.")
    except (OSError, ValueError) as e:
        print(f"Focus unchanged: {e}", file=sys.stderr)
        return 1
    return 0


def cmd_place(args) -> int:
    from modules import place
    if (args.action == "set") != bool(args.text):
        print('Use: place set "home office" | place show | place clear', file=sys.stderr)
        return 1
    try:
        if args.action == "set":
            print(f"Place of this computer: {place.set_place(args.text)}")
        elif args.action == "clear":
            print("The place is cleared." if place.clear() else "No place was set.")
        else:
            found = place.answer()
            print(f"{found['place']} ({found['source']}, {found['said_on']})" if "source" in found
                  else found["place"])
    except (OSError, ValueError) as e:
        print(f"Place unchanged: {e}", file=sys.stderr)
        return 1
    return 0


def _shift_history(character: str) -> list:
    """Her personality changes, read without the store's rename of an unreadable file."""
    try:
        data = json.loads(personality_growth.path_of(character).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return personality_growth._checked(data)["history"]


def cmd_digest(args) -> int:
    from modules import digest
    try:
        day = args.day and date.fromisoformat(args.day)
        print(digest.build(args.character, _shift_history, day, args.days))
    except (ValueError, OverflowError) as e:
        print(f"No digest: {e}", file=sys.stderr)
        return 1
    return 0


def _add_quiet_commands(sub):
    p = sub.add_parser("quiet", help="weekly quiet hours: add, list, remove, clear")
    p.add_argument("action", choices=("add", "list", "remove", "clear"))
    p.add_argument("values", nargs="*", help="add: DAYS FROM TO; remove: the number from list")
    p.set_defaults(func=cmd_quiet)

    p = sub.add_parser("focus", help="be quiet for the next hours, or end that")
    p.add_argument("action", choices=("on", "off"))
    p.add_argument("--hours", type=int, default=1,
                   help=f"1 to {quiet_hours.MAX_FOCUS_HOURS} (default 1); game and meeting are shorter")
    p.add_argument("--mode", choices=tuple(quiet_hours.MODES), default="focus")
    p.set_defaults(func=cmd_focus)

    p = sub.add_parser("place", help="where this computer is, in your words: set, show, clear")
    p.add_argument("action", choices=("set", "show", "clear"))
    p.add_argument("text", nargs="?", help='set: for example "home office"')
    p.set_defaults(func=cmd_place)

    p = sub.add_parser("digest", help="summary of a day from existing records, without a model")
    p.add_argument("--day", help="YYYY-MM-DD, the last day covered (default: today)")
    p.add_argument("--days", type=int, default=1, help="how many days ending there (default 1)")
    p.set_defaults(func=cmd_digest)


def _print_brief_settings(character) -> None:
    from modules.inbox import schedule

    saved = schedule.load(character)
    days = ",".join(quiet_hours.DAYS[day] for day in saved["days"])
    print(f"daily briefing: {saved['at']} on {days} (local time)" if saved["at"] else "daily briefing: off")
    print(f"inbox reminders: {'on' if saved['reminders'] else 'off'}")


def cmd_brief(args) -> int:
    from modules import briefing
    from modules.inbox import schedule

    try:
        if args.brief_command == "at":
            days = quiet_hours.parse_days(args.days)
            schedule.set_briefing(args.character, quiet_hours._clock(args.time), days)
        elif args.brief_command == "off":
            schedule.set_briefing(args.character, "")
        if args.brief_command:
            _print_brief_settings(args.character)
        else:
            print("\n".join(briefing.build(args.character, datetime.now())))
    except (OSError, ValueError) as e:
        print(f"Briefing: {e}", file=sys.stderr)
        return 1
    return 0


def _add_brief_commands(sub):
    p = sub.add_parser("brief", help="today's briefing; at, off, status set the daily notification")
    p.set_defaults(func=cmd_brief)
    actions = p.add_subparsers(dest="brief_command")
    at = actions.add_parser("at", help="send it daily at this local time")
    at.add_argument("time", help="HH:MM")
    at.add_argument("--days", default="daily", help="mon-fri, sat,sun or daily (default)")
    actions.add_parser("off", help="stop sending it")
    actions.add_parser("status", help="what is set")


_NOT_FOR_TERMINALS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]")


def cmd_ollama_key(args) -> int:
    """Saves the key only after Ollama Cloud accepted it; never prints it."""
    if args.forget:
        print("The saved key was deleted." if ollama_key.forget() else "No key was saved.")
        return 0
    try:
        text = (Path(args.file).expanduser().read_text(encoding="utf-8") if args.file
                else getpass.getpass("Ollama API key (hidden while you type): "))
        key = ollama_key.from_text(text)
        checked = LLMClient.check_ollama_key(key)
        if checked != "ok":
            print("Not saved: " + ("Ollama Cloud refused this key." if checked == "signed_out"
                                   else "Ollama Cloud could not be reached."), file=sys.stderr)
            return 1
        ollama_key.save(key)
    except (OSError, ValueError, EOFError) as e:
        print(f"Not saved: {e}", file=sys.stderr)
        return 1
    print("The key works and is saved.")
    return 0


def cmd_world(args) -> int:
    if not inner_world_enabled():
        print("not enabled")
        return 0
    try:
        if args.action == "ask":
            return _world_ask(args.character, " ".join(args.name))
        if args.action:
            inner_world_store.set_paused(args.character, args.action == "pause")
            print(f"inner world {'paused' if args.action == 'pause' else 'resumed'}")
            return 0
        home = load_home()
        state = inner_world_store.read_state(args.character, home)
    except (OSError, ValueError) as e:
        print(f"Could not read the inner world: {e}", file=sys.stderr)
        return 1
    print("\n".join(operator_view(home, state)) if state else "enabled; she has not lived there yet")
    return 0


def _world_ask(character: str, name: str) -> int:
    """Only an action of her home; nothing outside it can be asked for here."""
    home = load_home()
    action_id = asking.find(home, name)
    if action_id is None:
        known = ", ".join(sorted(home["actions"]))
        print(f"She has no such thing to do at home. Ask for one of: {known}", file=sys.stderr)
        return 1
    state = inner_world_store.read_state(character, home) or inner_world_store.initial_state(home, character)
    label = home["actions"][action_id]["label"]
    if not asking.possible(home, state, action_id):
        print(f"She cannot {label} as things are.", file=sys.stderr)
        return 1
    mind = MentalState()
    mind.startup(False, load_mental_state(character))
    ranked = InnerLife(home, state).rank(mind)
    says, after = asking.weigh(home, state, mind, ranked, action_id)
    inner_world_store.ask(character, action_id, says, after)
    if says:
        print(says)
    print(f"She will {label} now." if not state["paused"] else f"She is paused; she will {label} when resumed.")
    return 0


def cmd_usage(args) -> int:
    print("\n".join([*usage.report(args.days), *spare_voice.status_lines()[:2]]))
    return 0


def cmd_usage_limit(args) -> int:
    changes = {name: getattr(args, name) for name in usage.LIMIT_NAMES if getattr(args, name) is not None}
    try:
        if args.clear:
            usage.clear_limits()
        if changes:
            usage.set_limits(changes)
    except OSError as e:
        print(f"Not saved: {e}", file=sys.stderr)
        return 1
    print(usage.limit_line())
    return 0


def _count(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def _add_usage_commands(sub):
    p = sub.add_parser("usage", help="model requests and tokens used, limits and pauses")
    p.add_argument("--days", type=int, default=7)
    p.set_defaults(func=cmd_usage)
    limit = p.add_subparsers(dest="usage_command").add_parser("limit", help="set or clear daily limits")
    for name in usage.LIMIT_NAMES:
        limit.add_argument("--" + name.replace("_", "-"), type=_count, metavar="N")
    limit.add_argument("--clear", action="store_true", help="remove every limit")
    limit.set_defaults(func=cmd_usage_limit)
def cmd_panel(args) -> int:
    from modules import panel

    return panel.run(sys.modules[__name__], args.character, args.port, not args.no_open)


def _add_panel_command(sub):
    p = sub.add_parser("panel", help="a private control page in your browser, on this computer only")
    p.add_argument("--port", type=int, default=0, help="default: a random free port")
    p.add_argument("--no-open", action="store_true", help="only print the link")
    p.set_defaults(func=cmd_panel)
def cmd_audit(args) -> int:
    try:
        return _verify_audit() if args.verify else _list_audit(args)
    except (OSError, ValueError) as e:
        print(f"Could not read the audit log: {e}", file=sys.stderr)
        return 1


def _verify_audit() -> int:
    problem, torn, count = audit_log.verify()
    for where in torn:
        print(f"{where}: half a line, left by an interrupted writer; the chain continues after it")
    if problem:
        print(f"FAILED at {problem}")
        return 1
    print(f"OK: {count} line(s) in {len(audit_log.names())} file(s) chain correctly. {AUDIT_PROOF}")
    return 0


def _list_audit(args) -> int:
    since = date.fromisoformat(args.since).isoformat() if args.since else ""
    found = deque((r for r in audit_log.records()
                   if r["time"][:10] >= since and args.event in (None, r["event"])), maxlen=max(0, args.limit))
    for r in found:
        print("  ".join(filter(None, (str(r["number"]), r["time"], r["actor"], r["event"],
                                      r["subject"], r["result"]))))
    if not found:
        print("No audit lines.")
    return 0


AUDIT_PROOF = ("This shows accidental or careless changes, not lines cut off the end; someone with full "
               "access to the account could rebuild the whole chain.")


def _add_audit_commands(sub):
    p = sub.add_parser("audit", help="what was permitted, done and set (no contents); --verify the chain",
                       description="The audit log, oldest of the shown lines first. --verify: " + AUDIT_PROOF)
    p.add_argument("--limit", type=int, default=50, help="newest N lines (default 50)")
    p.add_argument("--event", help="only this event, e.g. proposal.started")
    p.add_argument("--since", metavar="YYYY-MM-DD", help="from this local day")
    p.add_argument("--verify", action="store_true", help="check the hash chain over all kept files")
    p.set_defaults(func=cmd_audit)


class _TerminalSafe:
    """Shows control and text-direction characters as \\uXXXX, so text a model
    wrote cannot recolour, hide or rewrite what the operator reads."""
    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        return self._stream.write(_NOT_FOR_TERMINALS.sub(lambda m: f"\\u{ord(m.group()):04x}", text))

    def __getattr__(self, name):
        return getattr(self._stream, name)


def main() -> int:
    streams = sys.stdout, sys.stderr
    acting = audit_log.acting.set("operator")
    sys.stdout, sys.stderr = _TerminalSafe(sys.stdout), _TerminalSafe(sys.stderr)
    try:
        return _main()
    finally:
        sys.stdout, sys.stderr = streams
        audit_log.acting.reset(acting)


def _main() -> int:
    from modules.inbox.commands import add_inbox_commands
    from modules.memory.local_records import add_local_only_commands
    from modules.memory.claude_archive import add_archive_commands
    from modules.routines.commands import add_routine_commands
    from modules.workers.commands import add_worker_commands

    ap = argparse.ArgumentParser(
        prog="sarah_ctl",
        description="Local operator controls for Sarah's proposals and archives.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("-c", "--character", default="sarah",
                    help="character whose proposals to operate on (default: sarah)")
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="read-only overview of daemon, stop, model, proposals, memory"
                   ).set_defaults(func=cmd_status)
    sub.add_parser("bodies", help="her bodies: what each can do, real or simulated (read-only)"
                   ).set_defaults(func=cmd_bodies)

    for add in (_add_proposal_commands, _add_goal_commands, _add_stop_commands, _add_memory_commands,
                _add_backup_commands, _add_panel_command, add_archive_commands, _add_model_commands,
                _add_voice_model_command, add_kept_model_commands):
        add(sub)
    add_files_commands(sub)
    add_project_commands(sub)
    add_skill_commands(sub)
    add_inbox_commands(sub)
    add_routine_commands(sub)
    add_worker_commands(sub)
    add_local_only_commands(sub)
    _add_lesson_commands(sub)
    _add_mood_commands(sub)
    _add_quiet_commands(sub)
    _add_usage_commands(sub)
    _add_doctor_command(sub)
    _add_audit_commands(sub)
    _add_upgrade_command(sub)
    _add_snapshot_commands(sub)
    _add_brief_commands(sub)
    _add_web_commands(sub)
    add_service_commands(sub)
    args = ap.parse_args()
    if args.func == "run":
        return asyncio.run(_run(args))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
