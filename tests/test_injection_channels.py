"""#105: every channel that carries text she did not write into a prompt. CHANNELS
is the list; a registered tool or context section in no row fails the test."""
import inspect
import re
import unittest

import modules.context
import modules.inner_world.report
import modules.soul.experience.lessons
import modules.tools.init_tools  # noqa: F401 - registers the real tools
from modules.tools.tool_registry import registry

# channel -> (who can write the text, tools that return it, context sections that show it)
CHANNELS = {
    "web page": ("any web site", (
        "browser_navigate", "browser_click", "browser_type", "browser_read_page",
        "browser_screenshot", "browser_accessibility_tree", "browser_network_log",
        "browser_clear_network_log", "browser_start_trace", "browser_stop_trace"), ()),
    "file names and contents": ("whoever sends or downloads a file", (
        "find_files", "search_files", "read_shared_file", "diff_directory", "check_new_downloads"), ()),
    "clipboard": ("whatever was last copied", ("get_clipboard", "set_clipboard"), ()),
    "window and player titles": ("any application", (
        "list_windows", "list_media_players", "media_status", "media_play_pause", "media_next",
        "media_previous"), ()),
    "logs": ("any process that logs", ("get_recent_logs", "container_logs", "service_status"), ()),
    "git output": ("commit authors", ("git_status", "git_log", "git_diff", "git_pull", "git_commit"), ()),
    "command and system output": ("programs, package and image authors, peers", (
        "run_command", "run_remote_command", "push_file_to_peer", "pull_file_from_peer",
        "get_system_info", "search_packages", "install_package", "remove_package", "update_system",
        "list_failed_services", "start_service", "stop_service", "restart_service",
        "list_containers", "list_images", "start_container", "stop_container",
        "restart_container", "tool_dispatch_check"), ()),
    "notifications and speech": ("the model's own words echoed back", (
        "send_notification", "speak", "avatar_move_to", "avatar_say", "avatar_play"), ()),
    "memories and changes": ("earlier turns and tools", (
        "store_memory", "retrieve_memory", "record_change", "get_recent_changes", "record_episode",
        "retrieve_episodes", "get_memory_summary"), ("RELEVANT MEMORIES",)),
    "facts": ("earlier turns and tools", (
        "consolidate_episode", "add_semantic_fact", "retract_semantic_fact", "retrieve_facts",
        "get_semantic_fact_summary"), ("RELEVANT FACTS",)),
    "profiles": ("the person, including a Discord display name", (
        "upsert_person_profile", "get_person_profile", "set_person_preference",
        "set_person_consent_boundary", "add_person_relationship_note"), ("ACTIVE PERSON",)),
    "identity and opinions": ("callers, Discord included", (
        "form_opinion", "get_opinion", "add_interest", "add_dislike", "add_relationship_note",
        "get_identity_summary"), ("AGENT",)),
    "inbox": ("the person and the model", ("add_inbox_item", "list_inbox", "complete_inbox_item"),
              ("INBOX",)),
    "goals and checkpoints": ("callers and earlier rounds", (
        "add_goal", "complete_goal", "create_goal", "list_active_goals", "update_goal",
        "mark_goal_active", "mark_goal_blocked", "request_goal_approval", "complete_goal_explicit",
        "abandon_goal"), ("ACTIVE GOALS",)),
    "proposals": ("the model's rationale and arguments", ("propose_action", "list_pending_actions"), ()),
    "journal and lessons": ("earlier rounds", (), ("RECENT EXPERIENCES", "MEASURED RESULTS")),
    "conversation history": ("the caller and earlier replies", (), ("RECENT CONVERSATION",)),
    "screen": ("anything on the screen", (), ("PERCEPTION", "SCREEN")),
    "peers": ("another node", (), ("HIVE",)),
    "body": ("robot telemetry", (), ("BODY",)),
    "simulated home": ("the simulation's data", (), ("INNER WORLD",)),
    "her own state": ("fixed words and numbers", (), ("MENTAL STATE",)),
    # The request itself and the model's replies have no tool or section of their own.
    "request": ("a Discord user", (), ()),
    "model reply": ("a model that was talked into it", (), ()),
}


def _sections():
    """Section headings the context code can write."""
    source = inspect.getsource(modules.context) + "".join((
        modules.soul.experience.lessons.CONTEXT_HEADING, "\n", modules.inner_world.report.HEADER))
    return set(re.findall(r"(?:^|\\n|[\"'])\[([A-Z][A-Z ]+)\]", source, re.M))


class EveryChannelHasARow(unittest.TestCase):
    def test_every_registered_tool_is_in_a_row(self):
        listed = {name for _, tools, _ in CHANNELS.values() for name in tools}
        real = {name for name, info in registry.get_all_tools().items() if info["description"] != "fixture"}
        self.assertEqual(real - listed, set())

    def test_every_context_section_is_in_a_row(self):
        listed = {name for _, _, sections in CHANNELS.values() for name in sections}
        found = _sections()
        self.assertGreater(len(found), 10)
        self.assertEqual(found - listed, set())


if __name__ == "__main__":
    unittest.main()
