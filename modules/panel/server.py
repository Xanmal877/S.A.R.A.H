"""The panel's HTTP side: loopback only, one sign-in per start, nothing but the listed paths."""
import hmac
import json
import secrets
import sys
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ADDRESS = "127.0.0.1"
BODY_LIMIT = 16 * 1024
IDLE_S = 60 * 60
STATIC = Path(__file__).parent / "static"
ASSETS = {"/": ("index.html", "text/html"), "/panel.css": ("panel.css", "text/css"),
          "/panel.js": ("panel.js", "text/javascript")}
HEADERS = {
    "Content-Security-Policy": ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
}


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _same(given, expected) -> bool:
    return isinstance(given, str) and hmac.compare_digest(given.encode(), expected.encode())


class PanelServer(ThreadingHTTPServer):
    """`state()` answers the reads; `actions[name](body)` makes a change and returns (ok, message)."""

    daemon_threads = False  # a run in progress finishes before the panel exits

    def __init__(self, port, state, actions, idle_s=IDLE_S):
        super().__init__((ADDRESS, port), _Handler)
        self.state, self.actions, self.idle_s = state, actions, idle_s
        self.token, self.session, self.csrf = (secrets.token_hex(32) for _ in range(3))
        self.hosts = {f"{ADDRESS}:{self.server_port}", f"localhost:{self.server_port}"}
        self.cookie = f"sarah_panel_{self.server_port}"
        self.lock = threading.Lock()
        self.signed_in = False
        self.busy = 0
        self.used_at = time.monotonic()

    @property
    def url(self) -> str:
        return f"http://{ADDRESS}:{self.server_port}/#{self.token}"

    def sign_in(self, token) -> None:
        with self.lock:
            if self.signed_in or not _same(token, self.token):
                raise Refused(403, "That sign-in link is wrong or already used. Start the panel again.")
            self.signed_in = True

    def idle(self) -> bool:
        return not self.busy and time.monotonic() - self.used_at >= self.idle_s

    def serve_until_idle(self) -> None:
        self.timeout = min(1.0, self.idle_s)
        while not self.idle():
            self.handle_request()

    def handle_error(self, request, client_address):
        print(f"panel: a request failed ({sys.exc_info()[0].__name__})", file=sys.stderr)


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, format, *args):
        pass

    def version_string(self):
        return "sarah-panel"

    def end_headers(self):
        for name, value in HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def send_error(self, code, message=None, explain=None):
        self._json(code, {"error": "Refused."})

    def do_GET(self):
        self._answer(self._get)

    def do_POST(self):
        self._answer(self._post)

    def _answer(self, handle):
        try:
            if self.headers.get_all("Host", []) not in [[host] for host in self.server.hosts]:
                raise Refused(421, "Wrong host.")
            handle()
        except Refused as e:
            self._json(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as e:  # noqa: BLE001 - say what broke, never a traceback in the answer
            self._json(500, {"error": f"The panel could not do that ({type(e).__name__})."})

    def _send(self, status, content_type, body, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, data, headers=()):
        self._send(status, "application/json", json.dumps(data).encode(), headers)

    def _signed_in(self) -> None:
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(self.server.cookie)
        except CookieError:
            morsel = None
        if not (self.server.signed_in and morsel and _same(morsel.value, self.server.session)):
            raise Refused(401, "Not signed in. Start the panel again and use its link.")

    def _get(self):
        if self.path in ASSETS:
            name, content_type = ASSETS[self.path]
            return self._send(200, content_type, (STATIC / name).read_bytes())
        if self.path != "/api/state":
            raise Refused(404, "No such page.")
        self._signed_in()
        # The page asks every few seconds; only asks made while someone uses it count.
        if self.headers.get("X-Panel-Active") == "1":
            self.server.used_at = time.monotonic()
        self._json(200, {"csrf": self.server.csrf, **self.server.state()})

    def _body(self) -> dict:
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isdigit() or "Transfer-Encoding" in self.headers:
            raise Refused(411, "A length is required.")
        if int(lengths[0]) > BODY_LIMIT:
            raise Refused(413, "That is too large.")
        if self.headers.get_content_type() != "application/json":
            raise Refused(415, "Only JSON.")
        try:
            body = json.loads(self.rfile.read(int(lengths[0])))
        except (ValueError, RecursionError):
            raise Refused(400, "Not valid JSON.") from None
        if not isinstance(body, dict) or not all(isinstance(value, str) for value in body.values()):
            raise Refused(400, "Expected text values.")
        return body

    def _post(self):
        if self.headers.get("Origin") != f"http://{self.headers['Host']}":
            raise Refused(403, "Wrong origin.")
        if self.path == "/api/session":
            return self._sign_in(self._body())
        self._signed_in()
        if not _same(self.headers.get("X-Panel-CSRF"), self.server.csrf):
            raise Refused(403, "This page is out of date. Reload it.")
        action = self.server.actions.get(self.path.removeprefix("/api/")) if self.path.startswith("/api/") else None
        if action is None:
            raise Refused(404, "No such action.")
        self._change(action, self._body())

    def _sign_in(self, body):
        self.server.sign_in(body.get("token"))
        self.server.used_at = time.monotonic()
        cookie = f"{self.server.cookie}={self.server.session}; Path=/; HttpOnly; SameSite=Strict"
        self._json(200, {"csrf": self.server.csrf}, [("Set-Cookie", cookie)])

    def _change(self, action, body):
        with self.server.lock:
            self.server.busy += 1
        try:
            ok, message = action(body)
        finally:
            with self.server.lock:
                self.server.busy -= 1
            self.server.used_at = time.monotonic()
        self._json(200 if ok else 409, {"message": message} if ok else {"error": message})
