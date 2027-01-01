"""Which tool definitions a request is shown (#114). Showing permits nothing: execution decides that."""
import re

from modules.memory.recall import rank
from modules.tools import orders

SHOW_TOOLS = "show_tools"
SHOW_LIMIT = 3
CORE = "core"

# group: (purpose, trigger words, tool names)
GROUPS = {
    CORE: ("always shown", "",
           "get_system_info propose_action list_pending_actions find_files search_files "
           "read_shared_file list_windows get_clipboard check_new_downloads remember_said"),
    "skills": ("what a tool needs", "tool tools skill skills", "describe_skill"),
    "machine": ("shell, change history",
                "command shell terminal script sudo run machine computer system disk cpu ram uptime change "
                "clock battery temperature network internet online",
                "check_machine run_command record_change get_recent_changes tool_dispatch_check"),
    "services": ("systemd",
                 "service daemon systemd systemctl unit failing failed",
                 "service_status start_service stop_service restart_service list_failed_services"),
    "packages": ("software",
                 "package install installed uninstall remove update upgrade pacman apt dnf software",
                 "install_package remove_package search_packages update_system"),
    "containers": ("docker/podman",
                   "container docker podman image compose",
                   "list_containers list_images container_logs start_container stop_container restart_container"),
    "git": ("repositories",
            "git repo repository commit branch diff pull push merge",
            "git_status git_log git_diff git_pull git_commit"),
    "projects": ("user's projects", "project unpushed uncommitted", "list_projects project_status"),
    "files": ("directory changes", "file folder directory download document",
              "diff_directory write_new_file move_shared_file bin_shared_file undo_file_change"),
    "memory": ("facts, episodes",
               "remember forget memories memorize recall fact episode",
               "store_memory retrieve_memory record_episode retrieve_episodes get_memory_summary "
               "consolidate_episode add_semantic_fact retract_semantic_fact retrieve_facts "
               "get_semantic_fact_summary"),
    "identity": ("your opinions, interests",
                 "opinion interest hobby dislike identity personality relationship",
                 "form_opinion get_opinion add_interest add_dislike add_relationship_note get_identity_summary"),
    "goals": ("your goals", "goal plan",
              "add_goal complete_goal create_goal list_active_goals update_goal mark_goal_active "
              "mark_goal_blocked request_goal_approval complete_goal_explicit abandon_goal"),
    "people": ("people", "person profile preference prefers consent boundary",
               "upsert_person_profile get_person_profile set_person_preference "
               "set_person_consent_boundary add_person_relationship_note"),
    "inbox": ("their list: tasks, shopping, ideas",
              "inbox shopping task todo idea note remind reminder due deadline",
              "add_inbox_item list_inbox complete_inbox_item"),
    "browser": ("web",
                "browser browse website webpage url http https page site click navigate screenshot online link",
                "browser_navigate browser_click browser_type browser_read_page browser_screenshot "
                "browser_accessibility_tree browser_network_log browser_clear_network_log "
                "browser_start_trace browser_stop_trace"),
    "desktop": ("clipboard, notify",
                "clipboard copy paste notify notification popup",
                "set_clipboard send_notification"),
    "media": ("playback", "media music song track play playing pause skip video spotify",
              "list_media_players media_play_pause media_next media_previous media_status"),
    "logs": ("journal", "log logs journal journalctl error crash",
             "get_recent_logs"),
    "avatar": ("your body, voice", "avatar overlay speak aloud animation bubble",
               "avatar_move_to avatar_say avatar_play speak"),
    "peers": ("other machines", "peer remote ssh host rsync transfer hive",
              "run_remote_command push_file_to_peer pull_file_from_peer"),
    "web": ("look things up", "google", "look_up"),
    "workers": ("work she can give out", "worker workers job jobs",
                "start_worker worker_status worker_report stop_worker"),
}
PHRASES = {"web": re.compile(
    r"\b(?:look(?:ing|ed|s)?(?: \w+)? up|search the (?:web|internet)|newest version of|news about)\b", re.IGNORECASE)}

_GROUP_OF = {name: group for group, (_, _, names) in GROUPS.items() for name in names.split()}

_HEADER = (f'More tools by name; {{"tool": "{SHOW_TOOLS}", "args": {{"group": "..."}}}} '
           f'shows a group\'s definitions (at most {SHOW_LIMIT} per request).')


def group_of(name):
    return _GROUP_OF.get(name)


def matched_groups(text) -> set:
    record = [{"text": str(text)}]
    return {group for group, (_, triggers, _) in GROUPS.items()
            if rank(record, triggers.split(), lambda row: row["text"])
            or group in PHRASES and PHRASES[group].search(record[0]["text"])}


class ToolView:
    """What one request has been shown so far. `tools` is always the permitted name/description map."""
    def __init__(self, request="", goal=""):
        self._groups = {CORE} | matched_groups(f"{request}\n{goal}")
        self._ordered = orders.given(request)
        self._described = set()
        self._shows = 0

    @property
    def work(self) -> bool:
        """The request is about something a tool does, not plain talk."""
        return self._ordered or self._groups != {CORE}

    def at_hand(self, tools, define, kept) -> str:
        """For plain talk: what she could reach for in a few words, and only the `kept` tools in full."""
        groups = {group_of(name) for name in tools} - {None, CORE}
        self._described.update(name for name in kept if name in tools)
        rows = [f"{name} ({purpose})" for name, (purpose, _, _) in GROUPS.items() if name in groups]
        return "\n".join([*(define(name, tools[name]) for name in kept if name in tools), ", ".join(rows)])

    def render(self, tools, define, whole_under=0) -> str:
        """Definitions for the open groups, the rest by name; never longer than all definitions."""
        lines = {name: define(name, desc) for name, desc in tools.items()}
        whole = "\n".join(lines.values())
        opened = [name for name in tools if group_of(name) is None or group_of(name) in self._groups]
        hidden = self._names(name for name in tools if name not in opened)
        lean = "\n".join([lines[name] for name in opened] + hidden)
        if len(whole) < whole_under or len(lean) >= len(whole):
            opened, lean = list(tools), whole
        self._described.update(opened)
        return lean

    def _names(self, hidden) -> list:
        by_group = {}
        for name in hidden:
            by_group.setdefault(group_of(name), []).append(name)
        rows = [f"{group} ({GROUPS[group][0]}): {', '.join(by_group[group])}"
                for group in GROUPS if group in by_group]
        return [_HEADER, *rows] if rows else []

    def show(self, args, tools, define) -> str:
        """The answer to show_tools."""
        self._shows += 1
        if self._shows > SHOW_LIMIT:
            return f"Error: {SHOW_TOOLS} works at most {SHOW_LIMIT} times per request."
        group = args.get("group")
        names = [name for name in tools if group_of(name) == group] if isinstance(group, str) else []
        if not names:
            open_here = {group_of(name) for name in tools}
            return "Error: no tools here in that group. Groups: " + ", ".join(
                name for name in GROUPS if name in open_here)
        self._described.update(names)
        return "\n".join(define(name, tools[name]) for name in names)

    def used(self, name) -> None:
        if name not in self._described and group_of(name):
            self._groups.add(group_of(name))

    def explain(self, name, tools, define):
        """For bad arguments to a tool seen only by name: its definition, once. Else None."""
        if name in self._described or name not in tools:
            return None
        self._described.add(name)
        return "Error: Invalid tool arguments. Definition:\n" + define(name, tools[name])
