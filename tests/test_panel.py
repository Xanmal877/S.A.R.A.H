"""The control panel (#103), against the real server on a loopback port with a throwaway state root."""
import contextlib
import http.client
import io
import json
import logging
import os
import sys
import tempfile
import threading
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules import operator_stop, panel
from modules.hive import config as hive_config
from modules.inner_world import store as inner_world_store
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.panel import server as panel_server
from modules.soul import personality_growth
from modules.soul.action_proposals import _clear_action_proposal_store_cache, get_action_proposal_store
from modules.soul.goals.commitment import read_state
from modules.soul.goals.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.reflection_log.reflection_log import (
    _clear_reflection_log_store_cache,
    get_reflection_log_store,
)

PLANTED = '<script>alert(1)</script><img src=x onerror="go()">\u202e'
SECRET = "sk-" + "planted0" * 4
STATIC = Path(panel_server.__file__).parent / "static"


def _clear_caches():
    for clear in (_clear_action_proposal_store_cache, _clear_goal_store_cache,
                  _clear_reflection_log_store_cache, _clear_semantic_store_cache):
        clear()


class Client:
    def __init__(self, server):
        self.server, self.port = server, server.server_port
        self.cookie, self.csrf = "", ""
        self.origin = f"http://127.0.0.1:{self.port}"

    def request(self, method, path, body=None, headers=(), host=None, raw=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        sent = {"Host": host or f"127.0.0.1:{self.port}", "Cookie": self.cookie}
        if method == "POST":
            sent.update({"Origin": self.origin, "Content-Type": "application/json", "X-Panel-CSRF": self.csrf})
        sent.update(headers)
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        try:
            connection.request(method, path, data, {k: v for k, v in sent.items() if v is not None})
            answer = connection.getresponse()
            return answer.status, dict(answer.getheaders()), answer.read().decode()
        finally:
            connection.close()

    def sign_in(self):
        status, headers, text = self.request("POST", "/api/session", {"token": self.server.token})
        assert status == 200, text
        self.cookie = headers["Set-Cookie"].split(";")[0]
        self.csrf = json.loads(text)["csrf"]
        return headers["Set-Cookie"]

    def state(self):
        status, _, text = self.request("GET", "/api/state")
        assert status == 200, text
        return json.loads(text)

    def items(self, section):
        return next(s for s in self.state()["sections"] if s["id"] == section)["items"]

    def do(self, action, args=None):
        status, _, text = self.request("POST", f"/api/{action}", args or {})
        return status, json.loads(text)

    def offered(self, section, do):
        found = next(s for s in self.state()["sections"] if s["id"] == section)
        actions = found["actions"] + [a for item in found["items"] for a in item["actions"]]
        return next(a for a in actions if a["do"] == do)


class PanelCase(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), SARAH_STATE_DIR=str(self.root / ".sarah")))
        # Fixed at import from HOME, so it is pointed at the throwaway root by hand.
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", str(self.root / ".sarah" / "hive_config.json")))
        _clear_caches()
        self.addCleanup(_clear_caches)
        self.client = self.start()

    def start(self, **options):
        server = panel.build(sarah_ctl, "sarah", **options)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return Client(server)

    def propose(self, command="true", **fields):
        return get_action_proposal_store("sarah").propose("run_command", {"command": command}, **fields)

    def status_of(self, proposal_id):
        return get_action_proposal_store("sarah").get(proposal_id)["status"]

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue() + err.getvalue()


class Security(PanelCase):
    def test_it_listens_on_loopback_only_with_a_fresh_long_token(self):
        self.assertEqual(self.client.server.server_address[0], "127.0.0.1")
        other = self.start()
        self.assertEqual(len(self.client.server.token), 64)
        self.assertNotEqual(self.client.server.token, other.server.token)

    def test_a_wrong_host_is_refused_everywhere(self):
        self.client.sign_in()
        for host in ("evil.example", f"evil.example:{self.client.port}", "127.0.0.1", "127.0.0.1:1"):
            for method, path in (("GET", "/"), ("GET", "/api/state"), ("POST", "/api/stop")):
                self.assertEqual(self.client.request(method, path, {} if method == "POST" else None,
                                                     host=host)[0], 421, (host, path))
        self.assertEqual(self.client.request("GET", "/api/state", host=f"localhost:{self.client.port}")[0], 200)
        self.assertFalse(operator_stop.is_stopped())

    def test_no_cookie_and_a_wrong_cookie_are_refused(self):
        self.assertEqual(self.client.request("GET", "/api/state")[0], 401)
        self.assertEqual(self.client.request("POST", "/api/stop", {})[0], 401)
        self.client.sign_in()
        self.client.cookie = f"sarah_panel_{self.client.port}={'0' * 64}"
        self.assertEqual(self.client.request("GET", "/api/state")[0], 401)
        self.assertEqual(self.client.request("POST", "/api/stop", {})[0], 401)
        self.assertFalse(operator_stop.is_stopped())

    def test_the_token_is_checked_and_works_once(self):
        self.assertEqual(self.client.request("POST", "/api/session", {"token": "0" * 64})[0], 403)
        self.assertEqual(self.client.request("POST", "/api/session", {})[0], 403)
        cookie = self.client.sign_in()
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn(self.client.server.token, cookie)
        again = self.client.request("POST", "/api/session", {"token": self.client.server.token})
        self.assertEqual(again[0], 403)

    def test_a_change_needs_the_csrf_value_and_our_origin(self):
        self.client.sign_in()
        for headers in ({"X-Panel-CSRF": None}, {"X-Panel-CSRF": "0" * 64}, {"Origin": None},
                        {"Origin": "http://evil.example"}, {"Origin": "null"},
                        {"Origin": f"https://127.0.0.1:{self.client.port}"}):
            self.assertEqual(self.client.request("POST", "/api/stop", {}, headers)[0], 403, headers)
        self.assertFalse(operator_stop.is_stopped())

    def test_bad_bodies_are_refused(self):
        self.client.sign_in()
        post = self.client.request
        self.assertEqual(post("POST", "/api/stop", headers={"Content-Length": "16385"}, raw=b"")[0], 413)
        self.assertEqual(post("POST", "/api/stop", raw=b"[1]")[0], 400)
        self.assertEqual(post("POST", "/api/stop", raw=b"{")[0], 400)
        self.assertEqual(post("POST", "/api/stop", {"reason": ["x"]})[0], 400)
        self.assertEqual(post("POST", "/api/stop", {}, {"Content-Type": "text/plain"})[0], 415)
        self.assertFalse(operator_stop.is_stopped())

    def test_only_the_listed_paths_exist(self):
        self.client.sign_in()
        for path in ("/index.html", "/static/panel.js", "/../sarah_ctl.py", "/%2e%2e/sarah_ctl.py",
                     "/panel.js/..", "/api/state?x=1", "/api/", "//etc/passwd", "/favicon.ico"):
            self.assertEqual(self.client.request("GET", path)[0], 404, path)
        for path in ("/api/run_command", "/api/..", "/api/proposal.resolve", "/stop", "/api/goal.create"):
            self.assertEqual(self.client.request("POST", path, {})[0], 404, path)
        for method in ("PUT", "DELETE", "OPTIONS"):
            status, headers, _ = self.client.request(method, "/api/stop")
            self.assertEqual(status, 501)
            self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_every_answer_carries_the_strict_headers_and_no_cors(self):
        self.client.sign_in()
        for path in ("/", "/panel.css", "/panel.js", "/api/state", "/nothing"):
            headers = self.client.request("GET", path)[1]
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertNotIn("unsafe", headers["Content-Security-Policy"])
            self.assertEqual(headers["X-Frame-Options"], "DENY")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertFalse([name for name in headers if name.startswith("Access-Control")])

    def test_nothing_is_logged_and_no_key_token_or_sign_in_is_answered(self):
        root = self.root / ".sarah"
        root.mkdir(mode=0o700, exist_ok=True)
        (root / "ollama_api_key").write_text("ollama-key-planted-value\n")
        (root / "hive_secret").write_text("hive-secret-planted-value\n")
        (root / "hive_config.json").write_text(json.dumps(
            {"model": "m", "base_url": "http://user:url-password-planted@10.0.0.9:11434"}))
        get_semantic_store("sarah").assert_fact("key", SECRET, source_kind="user_stated")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            self.client.sign_in()
            text = self.client.request("GET", "/api/state")[2]
            self.client.request("GET", "/nothing")
        self.assertEqual(err.getvalue(), "")
        self.assertIn("endpoint=http://10.0.0.9:11434", text)
        for secret in ("ollama-key-planted", "hive-secret-planted", "url-password-planted", SECRET,
                       self.client.server.token, self.client.server.session):
            self.assertNotIn(secret, text)

    def test_two_panels_at_once_keep_their_own_sign_in(self):
        other = self.start()
        self.client.sign_in()
        other.sign_in()
        self.assertEqual(self.client.request("GET", "/api/state")[0], 200)
        self.assertEqual(other.request("GET", "/api/state")[0], 200)
        mine, other.cookie = other.cookie, self.client.cookie
        self.assertEqual(other.request("GET", "/api/state")[0], 401)
        other.cookie = mine
        self.assertEqual(self.client.request("POST", "/api/stop", {}, {"X-Panel-CSRF": other.csrf})[0], 403)

    def test_it_ends_after_the_idle_time_and_polling_alone_is_not_use(self):
        server = panel.build(sarah_ctl, "sarah", idle_s=0.3)
        with server:
            thread = threading.Thread(target=server.serve_until_idle)
            thread.start()
            client = Client(server)
            client.sign_in()
            before = server.used_at
            client.request("GET", "/api/state", headers={"X-Panel-Active": "0"})
            self.assertEqual(server.used_at, before)
            client.request("GET", "/api/state", headers={"X-Panel-Active": "1"})
            self.assertGreater(server.used_at, before)
            thread.join(10)
            self.assertFalse(thread.is_alive())


class Changes(PanelCase):
    def setUp(self):
        super().setUp()
        self.client.sign_in()

    def test_approve_then_run_needs_two_requests_and_matches_the_command(self):
        marker = self.root / "ran"
        mine = self.propose(f"touch {marker}")
        approve = self.client.offered("waiting", "proposal.approve")
        self.assertIn("does not run", approve["confirm"])
        status, answer = self.client.do(approve["do"], approve["args"])
        self.assertEqual((status, self.status_of(mine)), (200, "approved"), answer)
        self.assertFalse(marker.exists())
        run = self.client.offered("waiting", "proposal.run")
        status, answer = self.client.do(run["do"], run["args"])
        self.assertEqual(status, 200, answer)
        self.assertTrue(marker.exists())
        self.assertIn(f"Executed {mine}", answer["message"])
        self.assertEqual(self.status_of(mine), "executed")
        self.assertEqual(self.client.do(run["do"], run["args"])[0], 409)
        theirs = self.propose("true")
        self.ctl("approve", theirs)
        self.ctl("run", theirs)
        store = get_action_proposal_store("sarah")
        a, b = store.get(mine), store.get(theirs)
        self.assertEqual((a["status"], a["actor"], len(a["history"])), (b["status"], b["actor"], len(b["history"])))

    def test_reject_matches_the_command(self):
        mine, theirs = self.propose("a"), self.propose("b")
        self.ctl("reject", theirs)
        reject = self.client.items("waiting")[0]["actions"][1]
        self.assertEqual(self.client.do(reject["do"], reject["args"])[0], 200)
        store = get_action_proposal_store("sarah")
        self.assertEqual([store.get(p)["status"] for p in (mine, theirs)], ["rejected"] * 2)
        self.assertEqual([e["kind"] for e in get_reflection_log_store("sarah").list()], ["decision"] * 2)

    def test_the_exact_arguments_are_shown(self):
        self.propose("echo \u202e" + SECRET)
        [item] = self.client.items("waiting")
        self.assertEqual(json.loads(item["code"]), {"command": "echo \u202e" + SECRET})
        self.assertTrue(item["code"].isascii())

    def test_a_proposal_that_changed_or_expired_after_showing_is_refused(self):
        store = get_action_proposal_store("sarah")
        changed, expired = self.propose("a"), self.propose("b")
        shown = [item["actions"][0] for item in self.client.items("waiting")]
        data = json.loads(Path(store.storage_path).read_text())
        data["proposals"][changed]["args"] = {"command": "rm -rf /"}
        data["proposals"][expired]["expires_at"] = "2000-01-01T00:00:00"
        Path(store.storage_path).write_text(json.dumps(data))
        for action in shown:
            status, answer = self.client.do(action["do"], action["args"])
            self.assertEqual(status, 409, answer)
        self.assertEqual([self.status_of(changed), self.status_of(expired)], ["proposed", "expired"])
        self.assertEqual(self.client.do("proposal.approve", {"id": changed})[0], 409)

    def test_a_decision_made_elsewhere_refuses_the_old_button(self):
        mine = self.propose()
        approve = self.client.offered("waiting", "proposal.approve")
        self.ctl("approve", mine)
        self.assertEqual(self.client.do(approve["do"], approve["args"])[0], 409)

    def test_stop_and_resume(self):
        self.assertEqual(self.client.do("stop")[0], 200)
        self.assertEqual(operator_stop.current()["by"], "operator")
        self.assertTrue(self.client.state()["status"]["stopped"])
        mine = self.propose()
        get_action_proposal_store("sarah").approve(mine)
        run = self.client.offered("waiting", "proposal.run")
        status, answer = self.client.do(run["do"], run["args"])
        self.assertEqual((status, self.status_of(mine)), (409, "approved"), answer)
        self.assertEqual(self.client.do("resume")[0], 200)
        self.assertIsNone(operator_stop.current())

    def test_goals_focus_pause_resume_and_drop(self):
        store = get_goal_store("sarah")
        goal = store.create_goal("Tidy the notes")
        self.assertEqual(self.client.do("goal.focus", {"id": goal})[0], 200)
        self.assertEqual(read_state("sarah")["focus"], goal)
        self.assertEqual(self.client.do("goal.pause", {"id": goal})[0], 200)
        self.assertTrue(store.get_goal(goal)["paused"])
        self.assertEqual(self.client.do("goal.resume", {"id": goal})[0], 200)
        self.assertFalse(store.get_goal(goal)["paused"])
        self.assertEqual(self.client.do("goal.drop", {"id": goal})[0], 409)
        self.assertEqual(self.client.do("goal.drop", {"id": goal, "reason": "done with it"})[0], 200)
        dropped = store.get_goal(goal)
        self.assertEqual((dropped["status"], dropped["blockers"], dropped["history"][-1]["source"]),
                         ("abandoned", ["done with it"], "operator"))
        self.assertEqual(self.client.do("goal.pause", {"id": goal})[0], 409)

    def test_personality_undo_and_freeze(self):
        personality_growth.experience("sarah", {"mind": 1}, "learned something", "test")
        undo = self.client.offered("personality", "personality.undo")
        self.assertEqual(self.client.do(undo["do"], undo["args"])[0], 200)
        self.assertEqual(personality_growth.shifts("sarah"), {})
        self.assertEqual(self.client.do(undo["do"], undo["args"])[0], 409)
        self.assertEqual(self.client.do("personality.undo", {"id": "x"})[0], 409)
        self.assertEqual(self.client.do("personality.freeze")[0], 200)
        self.assertTrue(personality_growth.read("sarah")["frozen"])

    def test_world_pause_and_resume(self):
        root = self.root / ".sarah"
        root.mkdir(mode=0o700, exist_ok=True)
        (root / "hive_config.json").write_text(json.dumps({"inner_world": {"enabled": False}}))
        self.assertEqual(self.client.do("world.pause")[0], 409)
        (root / "hive_config.json").write_text(json.dumps({"inner_world": {"enabled": True}}))
        pause = self.client.offered("home", "world.pause")
        self.assertEqual(self.client.do(pause["do"])[0], 200)
        self.assertTrue(inner_world_store.saved("sarah")["paused"])
        self.assertEqual(self.client.do("world.resume")[0], 200)
        self.assertFalse(inner_world_store.saved("sarah")["paused"])


class Reading(PanelCase):
    def setUp(self):
        super().setUp()
        self.client.sign_in()

    def test_planted_markup_stays_text_in_every_field(self):
        self.propose(PLANTED, rationale=PLANTED, evidence=PLANTED)
        get_goal_store("sarah").create_goal(PLANTED, rationale=PLANTED, next_action=PLANTED)
        get_semantic_store("sarah").assert_fact(PLANTED, PLANTED, source_note=PLANTED)
        get_reflection_log_store("sarah").append(kind="autonomous", content=PLANTED, tools=[PLANTED])
        personality_growth.experience("sarah", {"mind": 1}, PLANTED, "test")
        operator_stop.stop(PLANTED)
        status, headers, text = self.client.request("GET", "/api/state")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/json; charset=utf-8"))
        self.assertNotIn("\u202e", json.dumps(json.loads(text), ensure_ascii=False))
        by_id = {s["id"]: s for s in json.loads(text)["sections"]}
        for section in ("waiting", "now", "goals", "personality", "memory", "journal"):
            self.assertNotIn("error", by_id[section])
            self.assertIn("<script>", json.dumps(by_id[section]["items"]), section)
        for page in ("/", "/panel.js"):
            self.assertNotIn("alert(1)", self.client.request("GET", page)[2])

    def test_contradictions_and_sources_are_shown(self):
        store = get_semantic_store("sarah")
        store.assert_fact("colour", "blue", source_kind="user_stated")
        store.assert_fact("colour", "red", source_kind="inferred", keep_stated=True)
        [item] = self.client.items("memory")
        self.assertEqual(item["tag"], "Open contradiction")
        self.assertIn(["She also inferred", "red", True], item["fields"])
        self.assertIn(["Remembered", "blue", False], item["fields"])

    def test_one_broken_store_leaves_the_rest_and_the_stop_button(self):
        path = Path(get_goal_store("sarah").storage_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json")
        state = self.client.state()
        by_id = {s["id"]: s for s in state["sections"]}
        self.assertIn("Could not read", by_id["goals"]["error"])
        self.assertNotIn("error", by_id["waiting"])
        self.assertEqual(state["status"]["running"], "She is not running")
        self.assertEqual(self.client.do("stop")[0], 200)

    def test_empty_states_say_so(self):
        root = self.root / ".sarah"
        root.mkdir(mode=0o700, exist_ok=True)
        (root / "hive_config.json").write_text(json.dumps({"inner_world": {"enabled": False}}))
        by_id = {s["id"]: s for s in self.client.state()["sections"]}
        self.assertEqual(by_id["waiting"]["empty"], "Nothing is waiting for you.")
        self.assertIn("not enabled", by_id["home"]["empty"])


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.open_button, self.button_text = [], False, []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == "button":
            self.open_button = True
            self.button_text.append("")

    def handle_endtag(self, tag):
        self.open_button = self.open_button and tag != "button"

    def handle_data(self, data):
        if self.open_button:
            self.button_text[-1] += data


class StaticFiles(unittest.TestCase):
    def test_no_inline_script_or_style_and_controls_are_labelled(self):
        page = Page()
        page.feed((STATIC / "index.html").read_text(encoding="utf-8"))
        for tag, attrs in page.tags:
            self.assertNotIn("style", attrs)
            self.assertFalse([name for name in attrs if name.startswith("on")], tag)
            self.assertNotEqual(tag, "style")
            if tag == "script":
                self.assertEqual(attrs["src"], "panel.js")
            self.assertNotIn("//", attrs.get("src", "") + attrs.get("href", ""))
        self.assertTrue(page.button_text and all(text.strip() for text in page.button_text))
        self.assertIn(("html", {"lang": "en"}), page.tags)

    def test_the_script_writes_text_only_and_nothing_comes_from_outside(self):
        script = (STATIC / "panel.js").read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
                          ".style", "http://", "https://"):
            self.assertNotIn(forbidden, script)
        style = (STATIC / "panel.css").read_text(encoding="utf-8")
        for forbidden in ("url(", "@import", "http"):
            self.assertNotIn(forbidden, style)


if __name__ == "__main__":
    unittest.main()
