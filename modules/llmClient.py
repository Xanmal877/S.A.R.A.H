import asyncio
import base64
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

from modules import cut, hermes_sign_in, ollama_key, operator_stop, usage
from modules.ollama_key import OLLAMA_CLOUD_URL, OLLAMA_KEY_REFUSED
from modules.model_capabilities import capabilities_for

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("LLMClient")

# The backend holds a decision to this shape; the orchestrator still validates it.
DECISION_SCHEMA = {"anyOf": [
    {"type": "object", "properties": {"tool": {"type": "string"}, "args": {"type": "object"}},
     "required": ["tool", "args"], "additionalProperties": False},
    *({"type": "object", "properties": {key: {"type": "string"}},
       "required": [key], "additionalProperties": False} for key in ("final_answer", "decline", "defer")),
    {"type": "object", "properties": {"silence": {"const": True}},
     "required": ["silence"], "additionalProperties": False},
]}


def _without_reasoning(text: str) -> str:
    """Drop the thoughts a reasoning model writes before its answer."""
    thoughts, end, answer = text.partition("</think>")
    return answer.lstrip() if end and not thoughts.lstrip().startswith("{") else text


UNAUTHORIZED = ("Error: the model server refused the request as unauthorized. For a cloud "
                "model, this machine's Ollama is not signed in (run `ollama signin`).")
CODEX_SIGNED_OUT = ("Error: OpenAI refused the request: this machine's Codex sign-in is "
                    "missing or expired (run `codex login`).")
HERMES_SIGNED_OUT = ("Error: OpenAI refused the request: Hermes on this machine has no working "
                     "OpenAI sign-in (run `hermes auth add openai-codex`).")
USAGE_LIMIT = "Error: the model's usage limit was reached. Try again later."
SPARE_GAME = "Error: a game has the graphics card, so the model on this computer is not used."
SPARE_MEMORY = "Error: too little memory is free for the model on this computer."
SPARE_UNKNOWN = "Error: free graphics memory cannot be read, so the model on this computer is not used."
SPARE_DOWN = "Error: the model on this computer does not answer either."
NAMED_ERRORS = (UNAUTHORIZED, CODEX_SIGNED_OUT, HERMES_SIGNED_OUT, OLLAMA_KEY_REFUSED, USAGE_LIMIT,
                SPARE_GAME, SPARE_MEMORY, SPARE_UNKNOWN, SPARE_DOWN, *usage.REFUSALS)
# Both reach OpenAI; they differ in whose sign-in is used.
OPENAI_APIS = ("openai-codex", "hermes")

# Owner, 2026-12-24: "Just use Luna 6.1 or the latest Luna from OpenAI". The
# endpoint is fixed: the sign-in only ever goes to OpenAI.
CODEX_URL = "https://chatgpt.com/backend-api/codex"
# Owner, 2026-12-30: Gemma 31B on Ollama Cloud with his key, which only ever goes here.


def _first_ms(body) -> int | None:
    """When the first word came, as the server itself timed it: loading the model and reading the prompt."""
    try:
        if "timings" in body:  # llama-server loaded at its start, so this is the prompt alone
            return round(body["timings"]["prompt_ms"])
        return round((body["load_duration"] + body["prompt_eval_duration"]) / 1e6)
    except (KeyError, TypeError):
        return None


def _http_error(error, unauthorized=UNAUTHORIZED) -> str:
    known = {401: unauthorized, 429: USAGE_LIMIT}
    status = getattr(error.response, "status_code", None)
    if status == 429:
        usage.note_retry_after((getattr(error.response, "headers", None) or {}).get("Retry-After"))
    return known.get(status, f"Error: HTTP request failed: {error!s}")


_FAILURE_KINDS = {USAGE_LIMIT: "limit", UNAUTHORIZED: "auth", CODEX_SIGNED_OUT: "auth",
                  HERMES_SIGNED_OUT: "auth", OLLAMA_KEY_REFUSED: "auth"}


def _failure_kind(reply) -> str | None:
    """Which failure a reply stands for, or None for an answer."""
    if not isinstance(reply, str) or not reply.startswith("Error:"):
        return None
    if reply in _FAILURE_KINDS:
        return _FAILURE_KINDS[reply]
    if "timed out" in reply:
        return "timeout"
    return "connect" if "Failed to connect" in reply else "other"


def _codex_token() -> str | None:
    """The access token from the Codex CLI sign-in; read per request, never stored or refreshed."""
    home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    try:
        token = json.loads(Path(home, "auth.json").read_text(encoding="utf-8"))["tokens"]["access_token"]
    except (OSError, ValueError, LookupError, TypeError):
        return None
    return token if isinstance(token, str) and token.count(".") == 2 else None


def _claims(token: str) -> dict:
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (ValueError, AttributeError, IndexError):
        return {}
    return claims if isinstance(claims, dict) else {}


def _expiry(token: str) -> float | None:
    expires = _claims(token).get("exp")
    return expires if type(expires) in (int, float) else None


def _lasts(token: str | None, missing: str, expired: str) -> str:
    if token is None:
        return missing
    expires = _expiry(token)
    if expires is None:
        return "present, expiry unknown"
    hours = (expires - time.time()) / 3600
    return expired if hours <= 0 else f"valid for {hours:.0f} h"


def codex_sign_in() -> str:
    """How long this machine's Codex sign-in lasts, read offline from the token."""
    return _lasts(_codex_token(), "missing (run `codex login`)", "expired (run `codex login`)")


def hermes_sign_in_status() -> str:
    """The same for Hermes's sign-in, without renewing it."""
    return _lasts(hermes_sign_in.ask(CODEX_URL, look=True),
                  "missing (run `hermes auth add openai-codex`)", "expired; Hermes renews it when it is used")


def _codex_headers(token: str) -> dict:
    headers = {"Authorization": f"Bearer {token}", "originator": "sarah", "User-Agent": "SARAH/1.0"}
    auth = _claims(token).get("https://api.openai.com/auth")
    account = auth.get("chatgpt_account_id") if isinstance(auth, dict) else None
    if isinstance(account, str) and account:
        headers["ChatGPT-Account-ID"] = account
    return headers


def _codex_text(lines) -> str:
    """The reply text; a reply that never says it completed is an error, not an answer."""
    deltas, done, completed = [], None, False
    for line in lines:
        if not line or not line.startswith("data: "):
            continue
        try:
            event = json.loads(line[len("data: "):])
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "response.output_text.delta":
            deltas.append(event.get("delta", ""))
        elif kind == "response.output_text.done":
            done = event.get("text")
        elif kind in ("response.failed", "response.incomplete", "error"):
            raise requests.exceptions.RequestException("the model did not finish its reply")
        elif kind == "response.completed":
            response = event.get("response")
            usage.note_tokens(response.get("usage") if isinstance(response, dict) else None,
                              "input_tokens", "output_tokens")
            completed = True
            break
    if not completed:
        raise requests.exceptions.RequestException("the model did not finish its reply")
    return done if isinstance(done, str) else "".join(deltas)


class LLMClient:
    """
    A swappable reasoning engine (Ollama/local model, OpenAI-compatible API, etc).
    This is NOT Sarah's identity - it's the cognitive component she currently
    happens to be running on. Her personality, memory, and goals live in
    agents/sarah_identity.md and the personality/memory modules, not here.
    """
    def __init__(self, base_url="http://localhost:11434", model="deepseek-v4-flash:cloud",
                 api_type="ollama", num_ctx: int = None, keep_alive=None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_type = api_type.lower()
        self.capabilities = capabilities_for(self.api_type, model)
        # Ollama context window, in tokens; None = model default
        self.num_ctx = self.capabilities["default_num_ctx"] if num_ctx is None else num_ctx
        # How long Ollama keeps this model resident in VRAM after a request
        # ("60s", a number of seconds, or 0 to unload straight away). None =
        # Ollama's server default (5 minutes) - which a caller that ticks more
        # often than that refills forever, leaving a model on the GPU that
        # nobody is using. See modules/perception/screen_watcher.py.
        self.keep_alive = keep_alive
        self.first_ms = None  # of the last local reply

    @classmethod
    def from_node_config(cls) -> "LLMClient":
        """
        Builds this node's default reasoning-engine client from
        ~/.sarah/hive_config.json ("model"/"api_type"/"num_ctx") instead of
        the class defaults, so different machines (e.g. the Pi "core" vs.
        desktop-class "peer" clients) can each run a different model
        without a code change. See modules/hive/config.py.
        """
        from modules.hive.config import load_config
        cfg = load_config()
        kwargs = {
            "model": cfg.get("model", "deepseek-v4-flash:cloud"),
            "api_type": cfg.get("api_type", "ollama"),
            "num_ctx": cfg.get("num_ctx"),
        }
        if cfg.get("base_url"):
            kwargs["base_url"] = cfg["base_url"]
        if "spare_voice" in cfg:
            from modules import spare_voice
            if client := spare_voice.joined(cfg, kwargs):
                return client
        return cls(**kwargs)

    @property
    def is_cloud_routed(self) -> bool:
        """
        True when this reasoning engine is not on this machine: Ollama's
        ":cloud" model tag routes through Ollama's cloud, and a non-loopback
        base_url is remote. Pure config inspection - never contacts the network.
        """
        return self._local_endpoint() is None

    @property
    def route(self) -> str:
        """local, cloud (a cloud model through this machine's Ollama) or unsupported.

        Owner ruling 2026-12-24 (#15): "Cloud is fine for chat and goals, screen
        stays local." Text reasoning may use the cloud route; images, screen
        descriptions and screen tools never do.
        """
        if self._local_endpoint():
            return "local"
        if self.api_type in (*OPENAI_APIS, "ollama-cloud"):
            return "cloud" if self.model.strip() else "unsupported"
        return "cloud" if self._cloud_endpoint() else "unsupported"

    def _cloud_endpoint(self) -> str | None:
        model = self.model.strip().lower()
        if self.api_type != "ollama" or not model.endswith((":cloud", "-cloud")):
            return None
        return self._loopback_base()

    def _text_endpoint(self) -> str | None:
        return self._local_endpoint() or self._cloud_endpoint()

    def _local_endpoint(self) -> str | None:
        model = self.model.strip().lower()
        if self.api_type not in ("ollama", "openai") or not model or any(
                marker in model for marker in (":cloud", "-cloud")):
            return None
        return self._loopback_base()

    def _loopback_base(self) -> str | None:
        if any(ch.isspace() or ord(ch) < 32 or ch in "\\?#" for ch in self.base_url):
            return None
        try:
            url = urlsplit(self.base_url)
            port = url.port
        except ValueError:
            return None
        host = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}.get(url.hostname)
        if not host or url.scheme not in ("http", "https") or url.username is not None or port == 0:
            return None
        return f"{url.scheme}://{host}{':' + str(port) if port is not None else ''}{url.path}"

    @staticmethod
    def _request_local(method, url, timeout, payload=None):
        with cut.session() as session:
            response = session.request(method, url, json=payload, timeout=timeout, allow_redirects=False)
            if 300 <= response.status_code < 400:
                raise requests.exceptions.RequestException("Local inference redirect refused.")
            response.raise_for_status()
            return response.json()

    def _openai_token(self) -> str | None:
        return hermes_sign_in.token(CODEX_URL, _expiry) if self.api_type == "hermes" else _codex_token()

    def _request_codex(self, method, path, timeout, payload=None):
        """`_codex_lines`, once more with a renewed sign-in when OpenAI refused the one Hermes held."""
        token = self._openai_token()
        if token is None:
            raise PermissionError("no OpenAI sign-in")
        try:
            return self._codex_lines(token, method, path, timeout, payload)
        except requests.exceptions.HTTPError as error:
            if self.api_type != "hermes" or getattr(error.response, "status_code", None) != 401:
                raise
            fresh = self._openai_token()
            if fresh is None or fresh == token:
                raise
        return self._codex_lines(fresh, method, path, timeout, payload)

    @staticmethod
    def _codex_lines(token, method, path, timeout, payload):
        """Lines of a streamed response, or JSON for a GET; only ever to CODEX_URL.
        `timeout` bounds each wait and the whole streamed reply."""
        with cut.session() as session:
            response = session.request(method, CODEX_URL + path, json=payload, headers=_codex_headers(token),
                                       timeout=timeout, allow_redirects=False, stream=payload is not None)
            if 300 <= response.status_code < 400:
                raise requests.exceptions.RequestException("Redirect refused.")
            if response.status_code == 401:
                hermes_sign_in.refused(token)
            response.raise_for_status()
            if payload is None:
                return response.json()
            response.encoding = "utf-8"
            deadline, buffer, lines = time.monotonic() + timeout, "", []
            for chunk in response.iter_content(chunk_size=None, decode_unicode=True):
                if time.monotonic() > deadline:
                    raise requests.exceptions.Timeout("the model's reply took too long")
                *finished, buffer = (buffer + chunk).split("\n")
                lines.extend(line.rstrip("\r") for line in finished)
            return lines + [buffer]

    @property
    def is_local(self) -> bool:
        """
        True only if this reasoning engine runs on this machine. Ollama's
        ":cloud" model suffix routes the request through Ollama's cloud
        proxy, and a non-loopback base_url means the engine is remote too.
        Privacy-sensitive context (e.g. screen OCR / screen awareness - see
        modules/perception/screen_watcher.py) should be gated on this,
        since a non-local engine means that data leaves the machine.
        """
        return not self.is_cloud_routed

    def describe_runtime(self) -> str:
        """
        Startup diagnostic/report helper: states the configured reasoning
        model, endpoint, and whether the model tag is cloud-routed. Pure
        config inspection - makes no network calls and never logs or emits
        any prompt content.
        """
        route = {
            "local": "local",
            "cloud": "cloud-routed through this machine's Ollama; chat and goals only, screen stays local",
            "unsupported": "unsupported route; blocked",
        }[self.route]
        endpoint = self.base_url
        if self.api_type in OPENAI_APIS and self.route == "cloud":
            owner = "Hermes" if self.api_type == "hermes" else "Codex"
            route = (f"OpenAI through this machine's {owner} sign-in; chat and goals only, "
                     "screen, clipboard, files and logs stay local")
            endpoint = CODEX_URL
        elif self.api_type == "ollama-cloud" and self.route == "cloud":
            route = "Ollama Cloud with the owner's key; chat and goals only, screen, clipboard, files and logs stay local"
            endpoint = OLLAMA_CLOUD_URL
        return (
            f"reasoning runtime: api_type={self.api_type}, "
            f"model={self.model} ({route}), endpoint={endpoint}, "
            f"input={'+'.join(self.capabilities['modalities'])}, "
            f"structured_output={self.capabilities['structured_output'] or 'unknown'}, "
            f"reasoning={self.capabilities['reasoning_output'] or 'unknown'}"
        )

    def capability_gaps(self, needs: str) -> list[str]:
        """The capabilities the configured model lacks for 'decide' or 'vision'."""
        have = set(self.capabilities["modalities"])
        if not self.capabilities["vision_input"]:
            have.discard("image")
        if self.capabilities["structured_output"]:
            have.add("structured_output")
        required = {"decide": ("text", "structured_output"), "vision": ("image",)}[needs]
        return [name for name in required if name not in have]

    def probe(self) -> str:
        """Whether the configured model could answer, without running it: ok,
        blocked (unsupported route), missing (not installed), signed_out (an
        Ollama cloud tag on an Ollama that is not signed in) or failed."""
        if self.api_type in OPENAI_APIS and self.route == "cloud":
            try:
                rows = self._request_codex("GET", "/models?client_version=99.0.0", timeout=10)["models"]
                return "ok" if self.model.strip() in {row["slug"] for row in rows} else "missing"
            except (requests.exceptions.RequestException, PermissionError, ValueError, LookupError, TypeError):
                return "failed"
        if self.api_type == "ollama-cloud" and self.route == "cloud":
            return self._probe_ollama_cloud()
        base = self._text_endpoint()
        if base is None:
            return "blocked"
        path, rows, field = (("/v1/models", "data", "id") if self.api_type == "openai"
                             else ("/api/tags", "models", "name"))
        try:
            names = {row[field] for row in self._request_local("GET", base + path, timeout=3)[rows]}
        except (requests.exceptions.RequestException, ValueError, LookupError, TypeError):
            return "failed"
        if self.api_type == "openai":  # llama-server serves its one loaded model under any name.
            return "ok" if names else "missing"
        model = self.model.strip()
        if (model if ":" in model else model + ":latest") not in names:
            return "missing"
        return "signed_out" if self.route == "cloud" and self._ollama_signed_out(base) else "ok"

    @staticmethod
    def _request_ollama_cloud(method, path, timeout, payload=None, key=None):
        key = key or ollama_key.read()
        if key is None:
            raise PermissionError("no Ollama key")
        with cut.session() as session:
            response = session.request(method, OLLAMA_CLOUD_URL + path, json=payload, timeout=timeout,
                                       headers={"Authorization": f"Bearer {key}", "User-Agent": "SARAH/1.0"},
                                       allow_redirects=False)
            if 300 <= response.status_code < 400:
                raise requests.exceptions.RequestException("Redirect refused.")
            response.raise_for_status()
            return response.json()

    def _cloud_name(self) -> str:
        """Ollama Cloud lists gemma4:31b; a local Ollama calls the same model gemma4:31b-cloud."""
        return self.model.strip().removesuffix("-cloud").removesuffix(":cloud")

    @staticmethod
    def check_ollama_key(key=None) -> str:
        """ok, signed_out (missing or refused) or failed. The model list is public, so it proves nothing."""
        try:
            LLMClient._request_ollama_cloud("POST", "/api/me", 10, key=key)
        except PermissionError:
            return "signed_out"
        except requests.exceptions.HTTPError as e:
            return "signed_out" if getattr(e.response, "status_code", None) in (401, 403) else "failed"
        except (requests.exceptions.RequestException, ValueError):
            return "failed"
        return "ok"

    def _probe_ollama_cloud(self) -> str:
        if (account := self.check_ollama_key()) != "ok":
            return account
        try:
            rows = self._request_ollama_cloud("GET", "/api/tags", 10)["models"]
            return "ok" if self._cloud_name() in {row["name"] for row in rows} else "missing"
        except (requests.exceptions.RequestException, PermissionError, ValueError, LookupError, TypeError):
            return "failed"

    def _ollama_cloud_generate(self, prompt: str, decision: bool) -> str:
        payload = {"model": self._cloud_name(), "prompt": prompt, "stream": False}
        if decision and self.capabilities["structured_output"]:
            payload["format"] = DECISION_SCHEMA
        try:
            reply = self._request_ollama_cloud("POST", "/api/generate", 120, payload)
            usage.note_tokens(reply, "prompt_eval_count", "eval_count")
            text = reply.get("response")
            if reply.get("done") is not True or reply.get("done_reason") == "length" or not isinstance(text, str):
                return "Error: HTTP request failed: the model did not finish its reply"
            return _without_reasoning(text)
        except PermissionError:
            return OLLAMA_KEY_REFUSED
        except requests.exceptions.HTTPError as e:
            return _http_error(e, unauthorized=OLLAMA_KEY_REFUSED)
        except requests.exceptions.Timeout:
            return "Error: LLM request timed out."
        except requests.exceptions.ConnectionError:
            return "Error: Failed to connect to the LLM server."
        except (requests.exceptions.RequestException, ValueError, AttributeError) as e:
            return f"Error: HTTP request failed: {type(e).__name__}"

    def _ollama_signed_out(self, base: str) -> bool:
        try:
            self._request_local("POST", base + "/api/me", timeout=3)
        except requests.exceptions.HTTPError as error:
            return getattr(error.response, "status_code", None) == 401
        except (requests.exceptions.RequestException, ValueError):
            return False
        return False

    def _codex_generate(self, prompt: str, decision: bool) -> str:
        payload = {"model": self.model.strip(), "instructions": "Answer the request.", "store": False,
                   "stream": True, "input": [{"role": "user", "content": [{"type": "input_text", "text": prompt}]}]}
        if decision and self.capabilities["structured_output"]:
            payload["text"] = {"format": {"type": "json_object"}}
        signed_out = HERMES_SIGNED_OUT if self.api_type == "hermes" else CODEX_SIGNED_OUT
        try:
            return _codex_text(self._request_codex("POST", "/responses", timeout=120, payload=payload))
        except PermissionError:
            return signed_out
        except requests.exceptions.HTTPError as e:
            return _http_error(e, unauthorized=signed_out)
        except requests.exceptions.Timeout:
            return "Error: LLM request timed out."
        except requests.exceptions.ConnectionError:
            return "Error: Failed to connect to the LLM server."
        except requests.exceptions.RequestException as e:
            return f"Error: HTTP request failed: {e!s}"

    def _sync_generate(self, prompt: str, decision: bool = False) -> str:
        if self.route == "unsupported":
            return self._send(prompt, decision)
        send = lambda: cut.result(lambda: self._send(prompt, decision))
        return usage.metered(usage.Call(self, prompt), send, _failure_kind)

    def _send(self, prompt: str, decision: bool) -> str:
        if self.api_type in OPENAI_APIS and self.route == "cloud":
            return self._codex_generate(prompt, decision)
        if self.api_type == "ollama-cloud" and self.route == "cloud":
            return self._ollama_cloud_generate(prompt, decision)
        base = self._text_endpoint()
        if base is None:
            return ("Error: local-only endpoint required: reasoning needs a loopback endpoint, "
                    "with a local model or a cloud model through this machine's Ollama.")
        reasoning = self.capabilities["reasoning_output"]
        try:
            if self.api_type == "ollama":
                url = f"{base}/api/generate"
                payload = {"model": self.model, "prompt": prompt, "stream": False}
                if decision and self.capabilities["structured_output"]:
                    payload["format"] = DECISION_SCHEMA
                if self.keep_alive is not None:
                    payload["keep_alive"] = self.keep_alive
                if self.num_ctx:
                    payload["options"] = {"num_ctx": self.num_ctx}
                body = self._request_local("POST", url, payload=payload, timeout=120)
                usage.note_tokens(body, "prompt_eval_count", "eval_count")
                text = body.get("response", "")
                self.first_ms = _first_ms(body)
            elif self.api_type == "openai":
                url = f"{base}/v1/chat/completions"
                # max_tokens is generous on purpose: a "thinking" model (see
                # models/*.gguf via llama-server) spends part of the budget
                # on a reasoning_content phase before the real answer - too
                # small a budget gets cut off mid-thought with empty content.
                payload = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "max_tokens": self.capabilities["max_output_tokens"] or 1024}
                if decision and self.capabilities["structured_output"]:
                    payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "decision", "schema": DECISION_SCHEMA}}
                body = self._request_local("POST", url, payload=payload, timeout=120)
                usage.note_tokens(body.get("usage"), "prompt_tokens", "completion_tokens")
                message = body["choices"][0]["message"]
                self.first_ms = _first_ms(body)
                text = message.get("content") or (
                    "" if reasoning == "think_tags" else message.get("reasoning_content", ""))
            else:
                raise ValueError(f"Unsupported api_type: {self.api_type}")
            return text if reasoning == "none" else _without_reasoning(text)
        except requests.exceptions.Timeout:
            return "Error: LLM request timed out."
        except requests.exceptions.ConnectionError:
            return "Error: Failed to connect to the LLM server."
        except requests.exceptions.HTTPError as e:
            return _http_error(e)
        except requests.exceptions.RequestException as e:
            return f"Error: HTTP request failed: {e!s}"
        except Exception as e:
            return f"Error: An unexpected error occurred: {e!s}"

    async def generate_response(self, prompt: str, system_prompt: str = "") -> str:
        """
        Generates a response given a prompt and a system prompt.
        """
        full_prompt = f"SYSTEM: {system_prompt}\n\nUSER: {prompt}" if system_prompt else prompt
        if await usage.yield_to_chat() and (stopped := operator_stop.refusal()):
            return stopped
        return await cut.run(self._sync_generate, full_prompt)

    async def generate_decision(self, prompt: str) -> str:
        if await usage.yield_to_chat() and (stopped := operator_stop.refusal()):
            return stopped
        return await cut.run(self._sync_generate, prompt, True)

    def _sync_generate_vision(self, prompt: str, image_b64: str) -> str:
        base = self._local_endpoint()
        if base is None:
            return "Error: local-only inference requires a local model and loopback endpoint."
        from modules import spare_voice
        send = lambda: cut.result(lambda: self._send_vision(base, prompt, image_b64))
        return spare_voice.seeing(lambda: usage.metered(usage.Call(self, prompt, "vision"), send, _failure_kind))

    def _send_vision(self, base: str, prompt: str, image_b64: str) -> str:
        try:
            if self.api_type != "ollama":
                raise ValueError("Vision generation currently only supports api_type='ollama'.")
            url = f"{base}/api/generate"
            payload = {"model": self.model, "prompt": prompt, "images": [image_b64], "stream": False}
            if self.keep_alive is not None:
                payload["keep_alive"] = self.keep_alive
            if self.num_ctx:
                payload["options"] = {"num_ctx": self.num_ctx}
            body = self._request_local("POST", url, payload=payload, timeout=120)
            usage.note_tokens(body, "prompt_eval_count", "eval_count")
            return body.get("response", "")
        except requests.exceptions.Timeout:
            return "Error: Vision request timed out."
        except requests.exceptions.ConnectionError:
            return "Error: Failed to connect to the local vision model."
        except requests.exceptions.HTTPError as e:
            return _http_error(e)
        except requests.exceptions.RequestException as e:
            return f"Error: HTTP request failed: {e!s}"
        except Exception as e:
            return f"Error: An unexpected error occurred: {e!s}"

    async def describe_image(self, image_b64: str, prompt: str) -> str:
        """
        Sends an image to this reasoning engine for a text description.
        Hard privacy boundary: refuses unless this client is local (see
        `is_local`). Screen images (modules/perception/screen_watcher.py)
        must never be sent anywhere non-local. This client also keeps
        any later reasoning that includes the description on loopback.
        """
        if not self.is_local:
            raise RuntimeError(
                "describe_image() refused: this LLMClient is not local. "
                "Images must only ever be sent to a local reasoning engine."
            )
        if self.capabilities["declared"] and self.capability_gaps("vision"):
            raise RuntimeError(f"describe_image() refused: model {self.model} has no image input.")
        return await cut.run(self._sync_generate_vision, prompt, image_b64)
