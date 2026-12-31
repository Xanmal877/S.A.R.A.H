"""The panel's plain words and newer sections (#109), against the real server."""
import ast
import json
import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from test_panel import PLANTED, PanelCase

from modules import auto_backup, quiet_hours, usage
from modules.files import shared
from modules.inbox import store as inbox_store
from modules.inner_world import store as inner_world_store
from modules.inner_world.home import load_home
from modules.panel import words
from modules.soul import personality_growth
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.action_proposals.action_proposals import APPROVAL_REQUIRED_TOOLS
from modules.soul.experience import lessons
from modules.soul.goals import own_goals
from modules.soul.goals.goals import get_goal_store

MODULES = Path(words.__file__).parents[1]


def signatures() -> dict:
    """Tool name to the argument names of the function registered under it."""
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in MODULES.rglob("*.py")]
    nodes = [node for tree in trees for node in ast.walk(tree)]
    functions = {node.name: {arg.arg for arg in node.args.args + node.args.kwonlyargs}
                 for node in nodes if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    found = {}
    for node in nodes:
        if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "register"
                and len(node.args) > 1 and isinstance(node.args[0], ast.Constant)):
            function = getattr(node.args[1], "attr", getattr(node.args[1], "id", None))
            if function in functions:
                found[node.args[0].value] = functions[function]
    return found


class Words(unittest.TestCase):
    def test_every_tool_that_needs_approval_has_a_sentence_using_its_own_arguments(self):
        self.assertEqual(APPROVAL_REQUIRED_TOOLS - set(words.SENTENCES), set())
        known = signatures()
        self.assertIn("restart_service", known)
        for tool, template in words.SENTENCES.items():
            if tool in known:
                self.assertLessEqual(set(re.findall(r"{(\w+)}", template)), known[tool], tool)

    def test_a_tool_the_table_cannot_describe_keeps_its_name(self):
        self.assertEqual(words.sentence("restart_service", {"service": "bluetooth"}), "Restart the bluetooth service")
        self.assertEqual(words.sentence("restart_service", {}), "restart_service")
        self.assertEqual(words.sentence("brand_new_tool", {"x": "y"}), "brand_new_tool")
        self.assertLess(len(words.sentence("run_command", {"command": "a" * 500})), 120)

    def test_dates_and_time_left_are_said_in_words(self):
        now = datetime.now().replace(hour=12, minute=30)
        self.assertEqual(words.when(now.isoformat()), "today 12:30")
        self.assertEqual(words.when((now - timedelta(days=1)).isoformat()), "yesterday 12:30")
        self.assertEqual(words.time_left((datetime.now() + timedelta(hours=23, seconds=5)).isoformat()), "in 23 h")

    def test_the_model_line(self):
        cloud = SimpleNamespace(model="gemma4:31b", api_type="ollama-cloud", route="cloud")
        self.assertEqual(words.model_line(cloud, False), "Gemma 31B on Ollama Cloud. Your screen, clipboard, "
                                                         "files and logs stay on this computer.")
        self.assertIn("except the shared folders", words.model_line(cloud, True))


class Sections(PanelCase):
    def setUp(self):
        super().setUp()
        self.client.sign_in()

    def section(self, name):
        found = next(s for s in self.client.state()["sections"] if s["id"] == name)
        self.assertNotIn("error", found)
        return found

    def test_people_and_requests_are_named_in_words(self):
        store = get_action_proposal_store("sarah")
        for person in ("local:operator", "discord:12345"):
            store.propose("restart_service", {"service": person[0]}, person_id=person)
        items = self.client.items("waiting")
        self.assertEqual(sorted(dict(item["facts"])["For"] for item in items), ["a person on Discord", "you"])
        for item in items:
            self.assertEqual(item["tool"], "restart_service")
            self.assertIn("She wants to: Restart the", item["title"])
            self.assertEqual(list(json.loads(item["code"])), ["service"])
        self.assertNotIn("local:operator", json.dumps(items))
        self.assertNotIn("discord:12345", json.dumps(items))

    def test_inbox_add_and_done_with_overdue_first(self):
        self.assertEqual(self.client.do("inbox.add", {"text": "water the plant"})[0], 200)
        inbox_store.add("sarah", inbox_store.OPERATOR, "pay the bill", source="chat", due="2000-01-01")
        first, second = self.client.items("inbox")
        self.assertEqual((first["title"], first["tag"], first["hers"]), ("pay the bill", "Overdue", True))
        self.assertEqual((second["title"], second["hers"]), ("water the plant", False))
        done = first["actions"][0]
        self.assertEqual(self.client.do(done["do"], done["args"])[0], 200)
        self.assertEqual([item["title"] for item in self.client.items("inbox")], ["water the plant"])
        self.assertEqual(self.client.do(done["do"], done["args"])[0], 409)
        self.assertEqual(self.client.do("inbox.add", {"text": "  "})[0], 409)
        self.assertEqual(self.client.do("inbox.done", {"id": "x"})[0], 409)
        self.assertEqual(self.section("inbox")["add"]["do"], "inbox.add")

    def test_focus_on_for_1_2_or_4_hours_and_off(self):
        offered = [a["args"].get("hours") for a in self.section("quiet")["actions"]]
        self.assertEqual(offered, ["1", "2", "4", None])
        self.assertEqual(self.client.do("focus.on", {"hours": "12"})[0], 409)
        self.assertIsNone(quiet_hours.quiet())
        self.assertEqual(self.client.do("focus.on", {"hours": "2"})[0], 200)
        self.assertIn("Quiet now: focus until", self.client.items("quiet")[0]["title"])
        self.assertEqual(self.client.do("focus.off")[0], 200)
        self.assertEqual(self.client.items("quiet")[0]["title"], "Not quiet now.")

    def test_personality_bars_and_unfreeze(self):
        [traits] = [i for i in self.client.items("personality") if i["key"] == "traits"]
        self.assertEqual(len(traits["bars"]), len(personality_growth.TRAITS))
        self.assertEqual(self.client.do("personality.freeze")[0], 200)
        unfreeze = self.client.offered("personality", "personality.unfreeze")
        self.assertEqual(self.client.do(unfreeze["do"], unfreeze["args"])[0], 200)
        self.assertFalse(personality_growth.read("sarah")["frozen"])

    def test_today_usage_lessons_backups_and_folders(self):
        client = SimpleNamespace(api_type="ollama", route="cloud", model="m")
        usage.metered(usage.Call(client, "x" * 40), lambda: "ok", lambda reply: None)
        usage.set_limits({"all_requests": 9})
        lessons.record({"id": "proposal-00000001", "tool": "restart_service", "args": {"service": "bluetooth"},
                        "status": "executed", "verification": "confirmed"}, "sarah")
        auto_backup.change(failed_since="2000-01-01T00:00:00+00:00", reason="the disk was full")
        (self.root / "Docs").mkdir()
        (self.root / "Notes").mkdir()
        shared.share(str(self.root / "Docs"), True)
        shared.share(str(self.root / "Notes"))
        self.assertIn("Proposals", dict(self.client.items("today")[0]["facts"]))
        spent = self.client.items("usage")[0]
        self.assertEqual(dict(spent["facts"])["Requests"], "1")
        self.assertIn("all requests 9", json.dumps(spent["fields"]))
        [lesson] = self.client.items("lessons")
        self.assertIn("1 of 1 checked runs worked (last confirmed today", lesson["title"])
        backup = self.client.items("backups")[0]
        self.assertEqual((backup["tag"], dict(backup["facts"])["Last good"]), ("Problem", "none yet"))
        self.assertIn("the disk was full", json.dumps(backup["fields"]))
        self.assertEqual([item["tag"] for item in self.client.items("folders")],
                         ["Cloud may read this", "This computer only"])
        self.assertEqual(self.section("folders")["actions"], [])
        self.assertEqual(self.section("usage")["actions"], [])

    def test_a_pause_in_effect_is_said(self):
        client = SimpleNamespace(api_type="ollama", route="cloud", model="m")
        usage.metered(usage.Call(client, "x", "autonomous"), lambda: "429", lambda reply: "limit")
        self.assertIn("paused until", json.dumps(self.client.items("usage")[0]["fields"]))

    def test_planted_markup_in_inbox_folders_and_lessons_stays_text(self):
        inbox_store.add("sarah", inbox_store.OPERATOR, PLANTED, source="operator", next_step=PLANTED)
        folder = self.root / '<img src=x onerror="go()">\u202e'
        folder.mkdir()
        shared.share(str(folder))
        lessons.record({"id": "proposal-00000001", "tool": "restart_service", "args": {"service": PLANTED},
                        "status": "executed", "verification": "confirmed"}, "sarah")
        sections = {name: self.section(name) for name in ("inbox", "folders", "lessons")}
        self.assertIn("<script>", sections["inbox"]["items"][0]["title"])
        self.assertIn("<img", sections["folders"]["items"][0]["title"])
        self.assertNotIn("<script>", sections["lessons"]["items"][0]["title"])
        self.assertNotIn("\u202e", json.dumps(sections, ensure_ascii=False))


class HerWords(PanelCase):
    def setUp(self):
        super().setUp()
        self.client.sign_in()

    def hers(self, section):
        return {label: who for item in self.client.items(section) for label, _, who in item["fields"]}

    def test_a_model_wrote_it(self):
        get_action_proposal_store("sarah").propose("run_command", {"command": "true"}, rationale="I think so")
        get_goal_store("sarah").create_goal("Tidy", rationale="It is messy", next_action="Look")
        self.assertEqual(self.hers("waiting"), {"Her reason": True})
        self.assertEqual(self.hers("goals"), {"Why": True, "Next step": True})

    def test_fixed_texts_of_the_runtime_are_not_hers(self):
        own_goals.consider("sarah", SimpleNamespace(purpose=1.0, explore=1.0, social_need=1.0,
                                                    recreation=1.0, rest=1.0))
        [goal] = self.client.items("goals")
        self.assertFalse(goal["hers"])
        self.assertEqual([who for _, _, who in goal["fields"]], [False, False])
        store = get_action_proposal_store("sarah")
        ran = store.propose("run_command", {"command": "true"})
        store.approve(ran)
        self.assertEqual(self.client.do(*[self.client.offered("waiting", "proposal.run")[k]
                                          for k in ("do", "args")])[0], 200)
        self.assertNotIn(True, self.hers("decided").values())
        personality_growth.experience("sarah", {"mind": 1}, "Simulated home: read the next book.", "home")
        self.assertFalse([i for i in self.client.items("personality") if i["hers"] or i["fields"]])

    def test_her_home_is_in_words_with_the_numbers_under_more(self):
        root = self.root / ".sarah"
        root.mkdir(mode=0o700, exist_ok=True)
        (root / "hive_config.json").write_text(json.dumps({"inner_world": {"enabled": True}}))
        inner_world_store.save_state("sarah", inner_world_store.initial_state(load_home()))
        [item] = self.client.items("home")
        self.assertEqual(item["title"], "She is resting.")
        self.assertEqual([who for _, _, who in item["fields"]], [False])
        self.assertIn("objects:", item["details"])


if __name__ == "__main__":
    unittest.main()
