"""What the panel says in place of ids, tool names and timestamps."""
import re
from datetime import datetime, timedelta

from modules import recovery
from modules.inbox.store import OPERATOR, one_line
from modules.llmClient import LLMClient
from modules.memory.semantic_memory import _person_label

VALUE_CHARS = 80
PLACES = {"discord": "a person on Discord"}

SENTENCES = {  # one row for every tool that needs approval; {name} is that tool's argument
    "run_command": "Run the command {command}",
    "shell": "Run the shell command {command}",
    "install_package": "Install the {package} package",
    "remove_package": "Remove the {package} package",
    "update_system": "Update the whole system",
    "start_service": "Start the {service} service",
    "stop_service": "Stop the {service} service",
    "restart_service": "Restart the {service} service",
    "start_container": "Start the {name} container",
    "stop_container": "Stop the {name} container",
    "restart_container": "Restart the {name} container",
    "git_pull": "Pull new commits into {repo_path}",
    "git_commit": "Commit the changes in {repo_path}",
    "run_remote_command": "Run the command {command} on {host}",
    "push_file_to_peer": "Copy {local_path} to {host}",
    "pull_file_from_peer": "Copy {remote_path} from {host} to this computer",
    "browser_navigate": "Open {url} in the browser",
    "browser_click": "Click “{text}” in the browser",
    "browser_type": "Type “{text}” into the browser",
    "browser_screenshot": "Take a picture of the browser page",
    "browser_clear_network_log": "Clear the browser's network log",
    "browser_start_trace": "Start recording a browser trace",
    "browser_stop_trace": "Stop recording the browser trace and save it",
    "media_play_pause": "Play or pause the media player",
    "media_next": "Skip to the next track",
    "media_previous": "Go back to the previous track",
    "set_clipboard": "Put “{text}” on your clipboard",
    "diff_directory": "List what changed in {path}",
    "form_opinion": "Form an opinion about {topic}",
    "add_interest": "Add the interest “{interest}”",
    "add_dislike": "Add the dislike “{dislike}”",
    "add_relationship_note": "Keep the note “{note}”",
    "add_goal": "Add the goal “{goal}”",
    "complete_goal": "Mark the goal “{goal}” done",
    "store_memory": "Remember {key}",
    "record_change": "Record a change that was made: {action}",
    "record_episode": "Remember that this happened: {content}",
    "consolidate_episode": "Turn a memory into a fact about {topic}",
    "add_semantic_fact": "Remember a fact about {topic}",
    "retract_semantic_fact": "Withdraw fact {fact_id}",
    "upsert_person_profile": "Create or update a profile of a person",
    "set_person_preference": "Record a person's preference: {pref_key}",
    "set_person_consent_boundary": "Record a person's boundary: {boundary_key}",
    "add_person_relationship_note": "Keep a note about a person: {note}",
    "create_goal": "Create the goal “{title}”",
    "update_goal": "Change the goal {goal_id}",
    "mark_goal_active": "Mark the goal {goal_id} active",
    "mark_goal_blocked": "Mark the goal {goal_id} blocked",
    "request_goal_approval": "Ask you to approve the goal {goal_id}",
    "complete_goal_explicit": "Mark the goal {goal_id} done",
    "abandon_goal": "Give up the goal {goal_id}",
    "write_new_file": "Write the new file {name}",
    "move_shared_file": "Move {path} to {to}",
    "bin_shared_file": "Put {path} in the bin",
    "undo_file_change": "Take back file change {number}",
    "start_worker": "Put the {worker} worker on a job",
}


def _value(value) -> str:
    text = one_line(value)
    return text if len(text) <= VALUE_CHARS else text[:VALUE_CHARS - 1] + "…"


def sentence(tool, args) -> str:
    """What the call would do, or the tool's name when the table cannot say it."""
    template = SENTENCES.get(tool)
    if template is None or not isinstance(args, dict):
        return str(tool)
    try:
        return template.format_map({name: _value(value) for name, value in args.items()})
    except KeyError:
        return str(tool)


def person(character, person_id) -> str:
    if not person_id:
        return ""
    if person_id == OPERATOR:
        return "you"
    place = str(person_id).partition(":")[0]
    return _person_label(character, person_id) or PLACES.get(place, "someone else")


def _local(iso):
    moment = datetime.fromisoformat(iso)
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment


def day(date, today) -> str:
    near = {0: "today", 1: "tomorrow", -1: "yesterday"}.get((date - today).days)
    return near or f"{date:%b} {date.day}" + ("" if date.year == today.year else f", {date.year}")


def when(iso) -> str:
    """'today 18:45', 'yesterday 09:00', 'Dec 24 18:45'."""
    try:
        moment = _local(iso)
        return f"{day(moment.date(), datetime.now().date())} {moment:%H:%M}"
    except (TypeError, ValueError, OverflowError, OSError):
        return str(iso or "unknown")


def date_word(text) -> str:
    try:
        return day(datetime.fromisoformat(text).date(), datetime.now().date())
    except (TypeError, ValueError, OverflowError):
        return str(text or "")


def time_left(iso) -> str:
    try:
        left = _local(iso) - datetime.now()
    except (TypeError, ValueError, OverflowError, OSError):
        return str(iso or "unknown")
    if left <= timedelta(0):
        return "now"
    minutes = int(left.total_seconds() // 60)
    if minutes < 60:
        return f"in {max(1, minutes)} min"
    return f"in {round(minutes / 60)} h" if minutes < 48 * 60 else f"in {left.days} days"


def stamps(text) -> str:
    """Every ISO timestamp inside a line, as a person would say it."""
    return re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:\d{2}|Z)?",
                  lambda found: when(found.group()), text)


def model_name(model: str) -> str:
    tag = re.sub(r"[-:]cloud$", "", model.strip())
    sized = re.fullmatch(r"([a-z]+)[\d.]*:(\d+)([bm])", tag)
    return f"{sized[1].capitalize()} {sized[2]}{sized[3].upper()}" if sized else tag or "No model"


def model_line(client, cloud_folders: bool) -> str:
    name = model_name(client.model)
    if client.route == "unsupported":
        return f"{name}: {recovery.say('blocked' if client.model.strip() else 'no_model')}"
    line = _route_line(client, name, cloud_folders)
    kind = recovery.state(client) if isinstance(client, LLMClient) else None
    return f"{line} {recovery.say(kind)}" if kind else line


def _route_line(client, name: str, cloud_folders: bool) -> str:
    if client.route == "local":
        return f"{name} on this computer. Its thinking happens here."
    where = {"hermes": " from OpenAI, through Hermes's sign-in",
             "openai-codex": " from OpenAI, through Codex's sign-in"}.get(client.api_type, " on Ollama Cloud")
    kept = "Your screen, clipboard, files and logs stay on this computer"
    if cloud_folders:
        kept += ", except the shared folders you marked for the cloud"
    return f"{name}{where}. {kept}."
