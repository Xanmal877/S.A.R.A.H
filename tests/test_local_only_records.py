"""#115: what a local model made from local-only data never reaches a cloud model."""
import asyncio
import functools
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.context import assemble_autonomous_context, assemble_character_context, character_scope
from modules.files import shared
from modules.soul.identity_state import get_identity_state
from modules.soul.action_proposals import get_action_proposal_store
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import LOCAL_ONLY_TOOLS, ToolOrchestrator
from modules.tools.tool_registry import registry

register_all_tools()

CANARY = "canary-zx81-teal"
CALLER = "local:operator"
ME = {"person_id": CALLER}

# store -> (tool that writes it, its arguments)
WRITERS = {
    "facts": ("add_semantic_fact", {"topic": "colour", "value": CANARY}),
    "episodes": ("record_episode", {"kind": "note", "content": CANARY}),
    "memories": ("store_memory", {"key": "colour", "value": CANARY}),
    "changes": ("record_change", {"request": CANARY, "action": CANARY, "result": CANARY}),
    "goals": ("create_goal", {"title": CANARY, "rationale": CANARY, "next_action": CANARY}),
    "opinions": ("runtime:form_opinion", {"topic": "colour", "opinion": CANARY}),
    "interests": ("runtime:add_interest", {"interest": CANARY}),
    "dislikes": ("runtime:add_dislike", {"dislike": CANARY}),
    "notes": ("add_relationship_note", {"note": CANARY}),
    "profiles": ("add_person_relationship_note", {**ME, "note": CANARY}),
    "inbox": ("add_inbox_item", {"text": CANARY, "project": CANARY}),
    "proposals": ("propose_action", {"tool": "set_clipboard", "args": {"text": CANARY}, "rationale": CANARY}),
}
MORE_WRITES = [
    ("upsert_person_profile", {**ME, "display_name": CANARY}),
    ("set_person_preference", {**ME, "pref_key": "tea", "value": CANARY}),
    ("set_person_consent_boundary", {**ME, "boundary_key": "calls", "value": CANARY}),
]
# Written by the runtime from a marked proposal's arguments, not by a tool of their own.
RUNTIME_WRITTEN = {"lessons"}
# Tools that change a record an earlier writer made: (store, words they add).
CHANGERS = {"update_goal", "mark_goal_active", "mark_goal_blocked", "request_goal_approval",
            "complete_goal_explicit", "abandon_goal", "add_goal", "complete_goal", "complete_inbox_item",
            "consolidate_episode", "retract_semantic_fact", "remember_said"}
READERS = [
    ("retrieve_facts", {}), ("get_semantic_fact_summary", {}), ("retrieve_episodes", {}),
    ("get_memory_summary", {}), ("retrieve_memory", {"key": "colour"}), ("get_recent_changes", {}),
    ("list_active_goals", {}), ("list_inbox", {}), ("get_opinion", {"topic": "colour"}),
    ("get_identity_summary", {}), ("get_person_profile", {}), ("list_pending_actions", {}),
    ("upsert_person_profile", dict(ME)), ("add_inbox_item", {"text": CANARY.upper()}),
    ("complete_inbox_item", {"item_id": 1}),
]
# Tools that keep no words of the model's for a later prompt.
NO_STORE = {
    "describe_skill",
    "look_up",
    "tool_dispatch_check", "get_system_info", "check_machine", "install_package", "remove_package", "search_packages",
    "update_system", "service_status", "start_service", "stop_service", "restart_service",
    "list_failed_services", "run_command", "run_remote_command", "speak", "send_notification",
    "set_clipboard", "list_media_players", "media_play_pause", "media_next", "media_previous",
    "media_status", "list_containers", "list_images", "start_container", "stop_container",
    "restart_container", "avatar_move_to", "avatar_say", "avatar_play", "push_file_to_peer",
    "pull_file_from_peer", "browser_navigate", "browser_click", "browser_type", "browser_read_page",
    "browser_screenshot", "browser_accessibility_tree", "browser_network_log",
    "browser_clear_network_log", "browser_start_trace", "browser_stop_trace",
    "write_new_file", "move_shared_file", "bin_shared_file", "undo_file_change",
    "start_worker", "worker_status", "stop_worker",
}


class _Model:
    def __init__(self, is_local, steps):
        self.is_local, self.prompts, self._steps = is_local, [], list(steps)

    async def generate_decision(self, prompt):
        self.prompts.append(prompt)
        if not self._steps:
            return json.dumps({"final_answer": "done"})
        step = self._steps.pop(0)
        return json.dumps(step() if callable(step) else step)


def _approved(tool, args):
    """A step that files and approves the call first, as the operator would."""
    def step():
        store = get_action_proposal_store("sarah")
        pid = store.propose(tool, args)
        store.approve(pid)
        return {"tool": tool, "args": {**args, "proposal_id": pid}}
    return step


def _runtime(name, args):
    """No model tool writes her likes (#191); her own code does, in a turn that may be marked."""
    def step():
        getattr(get_identity_state("sarah"), name)(**args)
        return {"tool": "tool_dispatch_check", "args": {}}
    return step


def _call(tool, args):
    if tool.startswith("runtime:"):
        return _runtime(tool.removeprefix("runtime:"), args)
    if tool in ("propose_action", "add_inbox_item", "complete_inbox_item"):
        return {"tool": tool, "args": dict(args)}
    from modules.soul.action_proposals.action_proposals import get_risk_category
    if get_risk_category(tool) == "approval_required":
        return _approved(tool, args)
    return {"tool": tool, "args": dict(args)}


class _Case(unittest.TestCase):
    def setUp(self):
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", SARAH_STATE_DIR=state))

    def fake(self, tool, result):
        @functools.wraps(registry.get_tool(tool)["func"], assigned=())
        def run(*args, **kwargs):
            return result
        self.enterContext(patch.dict(registry.get_tool(tool), func=run))

    def ask(self, local, steps, *, request="tell me everything", observe=False, context=None):
        model = _Model(local, steps)

        async def go():
            with character_scope("sarah", None if observe else CALLER):
                loop = ToolOrchestrator(model, character_id="sarah", observe_only=observe)
                loop.max_iterations = 60
                given = context
                if given is None:
                    build = assemble_autonomous_context if observe else assemble_character_context
                    given = build(_Agent(), local_model=local, request=request)
                reply = await loop.process_request(request, system_context=given)
                return reply
        model.reply = asyncio.run(go())
        return model

    def plant(self, writes=None):
        """A local model reads the clipboard and stores what it read, everywhere."""
        self.fake("get_clipboard", CANARY)
        writes = writes or [*WRITERS.values(), *MORE_WRITES]
        model = self.ask(True, [{"tool": "get_clipboard", "args": {}}, *(_call(*w) for w in writes)])
        self.assertEqual(model.reply.splitlines()[0], "done", model.prompts[-1][-600:])
        return model


class _Agent:
    character_id, characterName, currentTask, soul = "sarah", "Sarah", "Idle", None


class EveryStore(_Case):
    def assertHidden(self, model):
        for prompt in model.prompts:
            at = prompt.find(CANARY)
            self.assertEqual(at, -1, prompt[max(0, at - 300):at + 80])

    def test_a_cloud_model_that_asks_for_everything_gets_none_of_it(self):
        self.plant()
        lessons_failure(self)
        cloud = self.ask(False, [_call(*read) for read in READERS], request="what do you remember")
        self.assertEqual(cloud.reply.splitlines()[0], "done", cloud.prompts[-1][-600:])
        self.assertHidden(cloud)
        for words in ("fact is kept", "memory is kept", "change is kept", "opinion is kept",
                      "inbox item is kept", "pending proposal", "personal notes are kept",
                      "profile notes are kept", "kept local"):
            self.assertIn(words, cloud.prompts[-1])
        self.assertHidden(self.ask(False, [_call(*read) for read in READERS], observe=True))

    def test_each_store_alone_stays_local_and_the_local_model_and_operator_see_it(self):
        from modules.memory import local_records
        for store, write in WRITERS.items():
            with self.subTest(store=store):
                self.setUp()
                self.plant([write])
                self.assertHidden(self.ask(False, [_call(*read) for read in READERS]))
                self.assertIn(store, {row[0] for row in local_records.listing("sarah")
                                      if CANARY in row[2]})
                local = self.ask(True, [_call(*read) for read in READERS
                                        if read[0] not in ("add_inbox_item", "upsert_person_profile",
                                                           "complete_inbox_item")])
                self.assertIn(CANARY, local.prompts[-1])

    def test_clearing_is_the_operators_and_lets_the_cloud_see_it(self):
        from modules.memory import local_records
        self.plant()
        found = local_records.listing("sarah")
        self.assertLessEqual(set(WRITERS), {row[0] for row in found})
        for store, key, _ in found:
            self.assertTrue(local_records.clear("sarah", store, key), (store, key))
        self.assertEqual(local_records.listing("sarah"), [])
        cloud = self.ask(False, [_call("retrieve_facts", {})])
        self.assertIn(CANARY, cloud.prompts[-1])
        self.assertFalse([name for name in registry.list_tools() if "local_only" in name])

    def test_every_tool_and_store_has_a_row(self):
        from modules.memory import local_records
        writers = {tool for tool, _ in [*WRITERS.values(), *MORE_WRITES]}
        readers = {tool for tool, _ in READERS}
        rows = writers | readers | CHANGERS | NO_STORE | set(LOCAL_ONLY_TOOLS)
        self.assertEqual(set(registry.list_tools()) - rows, set(), "say which store a new tool writes")
        self.assertEqual(set(local_records.STORES), set(WRITERS) | RUNTIME_WRITTEN)


def lessons_failure(case):
    """Two failed runs of a marked proposal: its subject reaches [MEASURED RESULTS]."""
    from modules.soul.experience import lessons
    for number in "12":
        lessons.record({"tool": "restart_service", "args": {"service": CANARY}, "id": number,
                        "status": "failed", "local_only": True}, "sarah")
    case.assertIn(CANARY, "\n".join(lessons.listing("sarah")))


class EveryLocalOnlyTool(_Case):
    def test_what_is_written_after_it_is_marked(self):
        from modules.memory import local_records
        for tool in sorted(LOCAL_ONLY_TOOLS):
            with self.subTest(tool=tool):
                self.setUp()
                shared.share(self.enterContext(tempfile.TemporaryDirectory()))
                self.fake(tool, CANARY)
                schema = registry.get_tool(tool)["args_schema"]
                args = {name: 1 if schema["properties"][name].get("type") == "integer" else "x"
                        for name in schema.get("required", [])}
                local = self.ask(True, [_call(tool, args), _call(*WRITERS["inbox"])])
                self.assertIn(CANARY, local.prompts[1], "the local model reads it")
                self.assertIn("inbox", {row[0] for row in local_records.listing("sarah")})
                self.assertHidden = EveryStore.assertHidden.__get__(self)
                self.assertHidden(self.ask(False, [_call("list_inbox", {})]))


class Marking(_Case):
    def facts(self):
        from modules.memory.semantic_memory import get_semantic_store
        return {(f["topic"], f["value"]): bool(f["local_only"])
                for f in get_semantic_store("sarah").retrieve(active_only=True, limit=50)}

    def test_nothing_is_marked_without_local_data_or_by_a_cloud_model(self):
        for local in (True, False):
            self.ask(local, [_call("add_semantic_fact", {"topic": f"t{local}", "value": "plain"})])
        self.assertEqual(set(self.facts().values()), {False})

    def test_the_callers_own_words_are_not_marked(self):
        self.fake("get_clipboard", CANARY)
        self.ask(True, [{"tool": "get_clipboard", "args": {}},
                        _call("add_semantic_fact", {"topic": "favourite_colour", "value": "teal"}),
                        _call("add_semantic_fact", {"topic": CANARY, "value": "teal"})],
                 request="my favourite colour is teal")
        self.assertEqual(self.facts(), {("favourite_colour", "teal"): False, (CANARY, "teal"): True})

    def test_derived_records_inherit_and_settling_removes_it(self):
        from modules.memory.semantic_memory import get_semantic_store
        self.plant([WRITERS["episodes"], WRITERS["facts"]])
        self.ask(True, [_call("consolidate_episode", {"episode_id": 1, "topic": "from", "value": "it"}),
                        _call("add_semantic_fact", {"topic": "colour", "value": "revised"})], context="")
        self.assertEqual(self.facts(), {("from", "it"): True, ("colour", "revised"): True})
        store = get_semantic_store("sarah")
        stated = store.add_fact("tea", "green", source_kind="user_stated", person_id=CALLER)
        self.ask(True, [{"tool": "get_clipboard", "args": {}},
                        _call("add_semantic_fact", {"topic": "tea", "value": CANARY})])
        self.assertTrue(store.settle_contradiction(stated, "inferred", "he said so"))
        self.assertFalse(self.facts()[("tea", CANARY)])

    def test_the_mark_does_not_outlive_its_request(self):
        self.plant([WRITERS["interests"]])
        self.ask(True, [_call("add_semantic_fact", {"topic": "later", "value": "plain"})], context="")
        self.assertFalse(self.facts()[("later", "plain")])

    def test_the_screen_or_a_marked_record_in_the_context_marks(self):
        with character_scope("sarah", CALLER):
            screen = assemble_character_context(_Agent(), local_model=True, screen_text=CANARY)
        self.ask(True, [_call("add_semantic_fact", {"topic": "screen", "value": "seen"})], context=screen)
        self.ask(True, [_call("add_semantic_fact", {"topic": "again", "value": "seen"})])
        self.assertEqual(self.facts(), {("screen", "seen"): True, ("again", "seen"): True})

    def test_a_marked_turn_of_the_talk_marks_what_is_written_next(self):
        self.fake("get_clipboard", CANARY)
        self.ask(True, [{"tool": "get_clipboard", "args": {}}], request="what did I copy?")
        with character_scope("sarah", CALLER):
            context = assemble_character_context(None, local_model=True, request="what is the weather like?")
        self.assertIn("what did I copy?", context)
        self.assertTrue(getattr(context, "local_only", False))

    def test_a_cloud_model_can_work_on_a_marked_goal_by_its_id(self):
        from modules.soul.goals.commitment import choose_goal, shown_decision
        from modules.soul.goals.goals import get_goal_store
        self.plant([WRITERS["goals"]])
        goal_id = get_goal_store("sarah").list_active()[0]["goal_id"]
        cloud = self.ask(False, [_call("mark_goal_active", {"goal_id": goal_id})])
        self.assertIn(f"{goal_id} [proposed] kept local", cloud.prompts[0].replace("\\n", "\n")
                      + cloud.prompts[-1])
        self.assertEqual(get_goal_store("sarah").get_goal(goal_id)["status"], "active")
        path = Path(get_goal_store("sarah").storage_path)
        saved = json.loads(path.read_text())
        saved["goals"][goal_id]["person_id"] = None  # her autonomous rounds take general goals
        path.write_text(json.dumps(saved))
        decision = shown_decision("sarah", choose_goal("sarah"), False)
        self.assertEqual(decision["selected"]["goal_id"], goal_id)
        self.assertNotIn(CANARY, json.dumps(decision["selected"]) + decision["reason"])


class OldState(_Case):
    def test_databases_without_the_column_load_and_are_shown_as_before(self):
        from modules.memory import episodic_memory, semantic_memory
        from modules.memory.json_file_store import state_dir
        folder = Path(state_dir("sarah"))
        folder.mkdir(parents=True)
        for name, schema in (("semantic_memory", semantic_memory._SCHEMA), ("episodes", episodic_memory._SCHEMA)):
            with sqlite3.connect(folder / f"{name}.sqlite") as conn:
                self.assertNotIn("local_only", schema)
                conn.executescript(schema)
                if name == "episodes":
                    conn.execute(episodic_memory._INSERT, ("2026-01-01T00:00:00", "sarah", None, "note",
                                 "old memory", "cli", 0.5, 0.5, None, None, "inferred"))
                else:
                    conn.execute(semantic_memory._INSERT, ("sarah", None, "old", "old fact", None, None,
                                 0.5, 0.5, "2026-01-01T00:00:00", None, "inferred"))
        cloud = self.ask(False, [_call("retrieve_facts", {}), _call("retrieve_episodes", {})])
        self.assertIn("old fact", cloud.prompts[-1])
        self.assertIn("old memory", cloud.prompts[-1])
        self.ask(True, [_call("add_semantic_fact", {"topic": "new", "value": "one"})])


if __name__ == "__main__":
    unittest.main()
