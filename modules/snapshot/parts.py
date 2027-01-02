"""What goes into a snapshot and what stays. Every store under the state root is in one list."""

PARTS = ("identity", "personality", "mood", "people", "facts", "episodes", "saved", "journal",
         "lessons", "goals", "inbox", "home")
ALIASES = {"memories": ("facts", "episodes", "saved", "journal", "lessons")}
OPERATOR = "local:operator"

# Files of state/<character>/ that go in. The personality history is added by table(), from
# the store sarah_ctl passes in.
IN = {
    "identity_state.json": "identity",
    "mental_state.json": "mood",
    "person_profiles.json": "people",
    "semantic_memory.sqlite": "facts",
    "episodes.sqlite": "episodes",
    # Never a file of the state: the table of kept talk passages travels under this name.
    "passages.jsonl": "episodes",
    "memory.json": "saved",
    "memory.json.local_only": "saved",
    "history.json": "saved",
    "reflection_log.json": "journal",
    "lessons.json": "lessons",
    "goals.json": "goals",
    "inbox.json": "inbox",
    "inner_world.json": "home",
    # Hashes of what she was told to forget (#194); goes in whatever is left out.
    "forgotten.json": "facts",
}

OUT = {
    "skills.json": "part of the program, not state",
    "voice_tasks.json": "part of the program, not state",
    "opinion_tasks.json": "part of the program, not state",
    "focus_modes.json": "part of the program, not state",
    "on_request.json": "part of the program, not state",
    "keep.json": "part of the program, not state",
    "wants.json": "part of the program, not state",
    "queries.json": "part of the program, not state",
    "leaves.json": "part of the program, not state",
    "means.json": "part of the program, not state",
    "notebook.json": "part of the program, not state",
    "first.json": "part of the program, not state",
    "musing.json": "part of the program, not state",
    "conversations.json": "recent conversation, gone within a day anyway",
    "action_proposals.json": "proposals and approvals belong to this computer",
    "commitment.json": "which goal the current rounds are on",
    "projects.json": "paths of folders on this computer",
    "briefing.json": "settings of this installation",
    "routines.json": "routines of this installation",
    "written_by.json": "made by each installation for itself",
    "ollama_api_key": "a key",
    "hive_secret": "a key",
    "hive_key.pem": "a key",
    "hive_cert.pem": "a certificate of this computer",
    "hive_config.json": "model and network settings",
    "remember.json": "settings of this installation",
    "quiet_hours.json": "settings of this installation",
    "place.json": "where this computer is",
    "auto_backup.json": "settings of this installation",
    "shared_folders.json": "shared folder paths",
    "screen_exclusions.json": "screen settings",
    "screen_grant.json": "screen settings",
    "watch": "screen snapshots",
    "browser_profile": "browser data and sign-ins",
    "usage.json": "usage counts",
    "tool_counts.json": "how often tools of this computer ran and failed",
    "usage_limits.json": "usage limits",
    "held_notifications.json": "notifications waiting on this computer",
    "operator_stop.json": "the operator stop of this computer",
    "audit.jsonl": "the audit log of this computer",
    "backups": "backups",
    "workers": "jobs of this computer and their output",
    "job.json": "a job of this computer",
    "runner.json": "a job of this computer",
    "child.json": "a job of this computer",
    "exit.json": "a job of this computer",
    "heartbeat.json": "the running daemon",
    "daemon.pid": "the running daemon",
    "kept_models.json": "names model files on this computer's disks",
    "lines.json": "her own plain lines, part of the program",
    "sheet.json": "part of the program, not state",
}


def table(growth) -> dict:
    """File name -> part, for every file that goes in."""
    return {**IN, growth.path_of("sarah").name: "personality"}


def skipped(without) -> set:
    """The parts named by --without values (comma separated, `memories` means several)."""
    found = set()
    for name in (word.strip() for value in without for word in value.split(",")):
        if name not in PARTS and name not in ALIASES:
            raise ValueError(f"unknown part '{name[:40]}': use {', '.join((*ALIASES, *PARTS))}")
        found.update(ALIASES.get(name, (name,)))
    return found
