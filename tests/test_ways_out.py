"""Every place that can send something off the machine is listed with its gate, and no local-only
row gets through one (#195). The list is tests/ways_out.json; a site that is not in it fails."""
import ast
import asyncio
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from modules import spare_voice
from modules.context import assemble_character_context, character_scope
from modules.evals.sandbox import fake_tools
from modules.hive.server import SUPPORTED_TYPES, HiveServer
from modules.memory import local_mark, provenance, remember
from modules.memory.conversation import record_turn
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.mind import talk
from modules.soul.action_proposals.action_proposals import get_action_proposal_store, get_risk_category
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import active_person_id, get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.tools import on_request
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.web import leaves
from test_her_mind import Voice
from test_lean_prompt import Case

ROOT = Path(__file__).resolve().parents[1]
TABLE = json.loads(Path(__file__).with_name("ways_out.json").read_text(encoding="utf-8"))
OWNER = "local:operator"
MARK = "quagga"  # no message holds it
ASKS = ("what do you remember about my plans?", "what are you after?", "what do you think of Zanzibar?",
        "what is still waiting for me?", "how are you?")


def _imports(tree) -> dict:
    """{local name: dotted name} of everything imported anywhere in the file."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else \
                    alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.update({alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names})
    return names


def _dotted(node, names) -> str:
    if isinstance(node, ast.Name):
        return names.get(node.id, "")
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value, names)
        return f"{base}.{node.attr}" if base else f".{node.attr}"
    return ""


def _way(node, names, discord: bool) -> bool:
    if not isinstance(node, (ast.Attribute, ast.Name)):
        return False
    dotted = _dotted(node, names)
    if re.fullmatch(TABLE["names"], dotted):
        return True
    methods = TABLE["methods"] + (TABLE["discord_methods"] if discord else [])
    return isinstance(node, ast.Attribute) and node.attr in methods


def sites_in(source: str, path: str) -> set:
    tree, found = ast.parse(source), set()
    names, discord = _imports(tree), path.startswith("discord/")

    def walk(node, inside):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            inside = f"{inside}.{node.name}" if inside else node.name
        if _way(node, names, discord):
            # A cog only answers Discord: one line a file; test_the_cogs_read_no_memory holds it to that.
            where = "*" if path.startswith("discord/Cogs/") else inside or "<module>"
            found.add(f"{path}::{where}")
        for child in ast.iter_child_nodes(node):
            walk(child, inside)

    walk(tree, "")
    return found


def _sources():
    for pattern in ("modules/**/*.py", "discord/**/*.py", "scripts/**/*.py", "*.py"):
        for path in ROOT.glob(pattern):
            name = path.relative_to(ROOT).as_posix()
            if not name.startswith("scripts/test_support/"):
                yield name, path.read_text(encoding="utf-8")


class Listed(unittest.TestCase):
    def test_every_way_out_is_listed_with_a_gate(self):
        found = set().union(*(sites_in(source, path) for path, source in _sources()))
        self.assertEqual(sorted(found - set(TABLE["sites"])), [], "a new way out: list it with its gate")
        self.assertEqual(sorted(set(TABLE["sites"]) - found), [], "listed, but gone")

    def test_every_gate_has_a_proof_that_exists(self):
        for gate in {*TABLE["sites"].values(), *TABLE["gates"]}:
            kind, _, test = TABLE["gates"][gate]["proof"].partition(".")
            self.assertTrue(hasattr(globals().get(kind), test), gate)

    def test_the_walk_sees_each_kind(self):
        source = ("import requests, socket, subprocess as sp\nfrom urllib.request import urlopen\n"
                  "def f(page, runner=sp.run):\n requests.post(1)\n urlopen(1)\n socket.socket()\n page.goto(1)\n")
        tree = ast.parse(source)
        names = _imports(tree)
        seen = {_dotted(node, names) for node in ast.walk(tree) if _way(node, names, False)}
        self.assertEqual(seen, {"requests.post", "urllib.request.urlopen", "socket.socket", "subprocess.run",
                                ".goto"})
        self.assertEqual(sites_in("async def g(c):\n await c.send(1)\n", "discord/x.py"), {"discord/x.py::g"})

    def test_the_cogs_read_no_memory(self):
        for path in (ROOT / "discord" / "Cogs").glob("*.py"):
            names = _imports(ast.parse(path.read_text(encoding="utf-8"))).values()
            self.assertFalse([name for name in names if name.startswith(("modules.memory", "modules.soul",
                                                                          "modules.mind", "modules.context"))],
                             path.name)


class Kept(Case):
    """One local-only row in every store a talk or a prompt reads."""

    def setUp(self):
        super().setUp()
        with local_mark.scope(True, True):
            get_semantic_store("sarah").assert_fact("plans", f"a {MARK} trip", person_id=OWNER)
            get_semantic_store("sarah").assert_fact("home", f"the {MARK} key is under the mat")
            get_episodic_store("sarah").record("task", f"planned the {MARK} trip", person_id=OWNER)
            get_episodic_store("sarah").record("task", f"{MARK} plans are general")
            get_person_profile_store("sarah").add_relationship_note(OWNER, f"He plans a {MARK} trip")
            get_goal_store("sarah").create_goal(f"Book the {MARK}", status="active", person_id=OWNER, source="user")
            get_goal_store("sarah").create_goal(f"Ask about the {MARK}", status="active", source="self")
            identity = get_identity_state("sarah")
            identity.add_relationship_note(f"{MARK} is our joke")
            identity.form_opinion("Zanzibar", f"the {MARK} makes it", reasoning=f"a {MARK} story")
            identity.add_interest(f"{MARK} breeding")
            get_action_proposal_store("sarah").propose("restart_service", {"name": f"{MARK}"}, rationale=MARK)
            record_turn("sarah", OWNER, f"my {MARK} password", "noted", local=True)

    def talk(self, local: bool, leaves_machine: bool, person=OWNER, public=False) -> str:
        """Every prompt the model got and every reply, over a few questions that reach his records."""
        model, replies = Voice(line="Hm."), []
        model.is_local = local
        for text in ASKS:
            with character_scope("sarah", person), fake_tools({}):
                hands = ToolOrchestrator(model, character_id="sarah", leaves_machine=leaves_machine)
                replies.append(asyncio.run(talk.answer(None, hands, model, text, public=public)))
        return "\n".join([*model.prompts, *replies])


class Models(Kept):
    def test_a_local_model_on_this_computer_does_see_them(self):
        self.assertIn(MARK, self.talk(local=True, leaves_machine=False))

    def test_a_cloud_model_gets_none(self):
        self.assertNotIn(MARK, self.talk(local=False, leaves_machine=False))

    def test_an_assembled_context_for_the_cloud_holds_none(self):
        with character_scope("sarah", OWNER):
            for text in ASKS:
                context = assemble_character_context(request=text, local_model=False)
                self.assertNotIn(MARK, context, text)

    def test_the_spare_never_moves_a_local_request_to_the_cloud(self):
        voice = spare_voice.SpareVoice(model="gpt-oss:120b-cloud", api_type="ollama")
        for spare in (None, {"model": "tiny", "api_type": "ollama", "base_url": "http://127.0.0.1:1"}):
            with patch.object(spare_voice, "settings", return_value=spare), \
                    patch.object(voice, "_main", side_effect=AssertionError("sent to the cloud")), \
                    patch.object(voice, "_ask_spare", return_value=("Error: down", "down")), \
                    spare_voice.pinned(True):
                self.assertTrue(voice._sync_generate(f"the {MARK} trip").startswith("Error"))

    def test_after_a_fallback_the_request_still_holds_none(self):
        """A cloud request is put together without them, so the spare or a retry gets none either."""
        self.assertNotIn(MARK, self.talk(local=False, leaves_machine=False))
        sent = []
        voice = spare_voice.SpareVoice(model="gpt-oss:120b-cloud", api_type="ollama")
        spare = {"model": "tiny", "api_type": "ollama", "base_url": "http://127.0.0.1:1"}
        with patch.object(spare_voice, "settings", return_value=spare), \
                patch.object(voice, "_main", side_effect=lambda p, d: sent.append(p) or "Error: timed out"), \
                patch.object(voice, "_ask_spare", return_value=("ok", None)), \
                character_scope("sarah", OWNER), spare_voice.pinned(False):
            voice._sync_generate(assemble_character_context(request=ASKS[0], local_model=False))
        self.assertNotIn(MARK, "".join(sent))


class Discord(Kept):
    def test_to_him_in_private_even_with_a_local_model(self):
        self.assertNotIn(MARK, self.talk(local=True, leaves_machine=True))

    def test_to_anybody_else_and_in_a_server(self):
        self.assertNotIn(MARK, self.talk(local=True, leaves_machine=True, person="discord:666"))
        self.assertNotIn(MARK, self.talk(local=True, leaves_machine=True, public=True))


class Web(Kept):
    def test_a_search_cannot_carry_one(self):
        for local in (True, False):
            with local_mark.scope(local), self.subTest(local=local):
                words = provenance.caller_words.set(("look up trips",))
                self.addCleanup(provenance.caller_words.reset, words)
                # With a local model only his own words leave; a cloud one was never shown the row.
                self.assertEqual(bool(leaves.refusal(f"{MARK} trips")), local)
        self.assertNotIn(MARK, self.talk(local=False, leaves_machine=False))

    def test_what_she_reads_up_on_alone_is_never_a_local_only_interest(self):
        from modules.web import wonder

        self.assertNotIn(f"{MARK} breeding", wonder._interests("sarah"))
        self.assertFalse(wonder.may_leave("sarah", f"{MARK} breeding", f"{MARK} breeding news"))


class Peers(Kept):
    def test_a_peer_is_served_no_stored_row(self):
        server = HiveServer("here", 0)
        served = [asyncio.run(server._dispatch(kind, {})) for kind in sorted(SUPPORTED_TYPES | {"retrieve_facts"})]
        self.assertNotIn(MARK, json.dumps(served, default=str))

    def test_asking_a_peer_sends_the_kind_of_question_and_nothing_else(self):
        calls = [node for node in ast.walk(ast.parse((ROOT / "modules/hive/core.py").read_text()))
                 if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "_query"]
        self.assertTrue(calls)
        self.assertTrue(all(len(call.args) == 3 and isinstance(call.args[2], ast.Constant) and not call.keywords
                            for call in calls))


class Commands(unittest.TestCase):
    def test_what_takes_words_of_hers_off_the_machine_waits_for_his_yes(self):
        for tool in TABLE["needs_yes"]:
            self.assertEqual(get_risk_category(tool), "approval_required", tool)
            self.assertNotIn(tool, on_request.TOOLS)

    def test_a_worker_starts_unasked_only_with_his_own_words(self):
        tokens = [(provenance.caller_words, provenance.caller_words.set(("ask coder to list the open ports",))),
                  (remember.request, remember.request.set(remember.Request([], True))),
                  (active_person_id, active_person_id.set(OWNER))]
        for variable, token in reversed(tokens):
            self.addCleanup(variable.reset, token)
        with patch.object(on_request.workers_config, "changes_nothing", return_value=True):
            self.assertFalse(on_request.fits("start_worker", {"worker": "coder", "task": f"plan the {MARK} trip"}))

    def test_her_own_checks_send_nothing(self):
        senders = ("requests", "socket", "urllib", "modules.llmClient", "modules.web")
        for site, gate in TABLE["sites"].items():
            if gate == "own-child":
                used = _imports(ast.parse((ROOT / site.split("::")[0]).read_text(encoding="utf-8"))).values()
                self.assertFalse([name for name in used if name.startswith(senders)], site)

    def test_the_measurement_shuts_its_sockets(self):
        source = (ROOT / "scripts/measure_speed.py").read_text(encoding="utf-8")
        self.assertIn("socket.socket.connect = socket.socket.connect_ex = closed", source)

    def test_no_fixed_command_reads_a_memory(self):
        """A file that runs a command or opens a socket for itself takes nothing from the stores."""
        stores = ("modules.memory.semantic", "modules.memory.episodic", "modules.memory.conversation")
        for site, gate in TABLE["sites"].items():
            if gate in ("local-command", "public-fetch"):
                source = (ROOT / site.split("::")[0]).read_text(encoding="utf-8")
                used = _imports(ast.parse(source)).values()
                self.assertFalse([name for name in used if name.startswith(stores)], site)


if __name__ == "__main__":
    unittest.main()
