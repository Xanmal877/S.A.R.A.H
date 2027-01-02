"""One row for every way a model request can fail (#122): what happened, what to do
next and whether trying again helps. Nothing here ever changes the model."""
from contextvars import ContextVar
from dataclasses import dataclass
import re
import socket
import time
from urllib.parse import urlsplit

from modules import llmClient, ollama_key, operator_stop, usage


@dataclass(frozen=True)
class Row:
    sentence: str
    step: str
    again: str


_USE = "sarah_ctl.py model use MODEL --api-type TYPE"
_NOT_UNTIL = "Trying again will not help until that is done."

ROWS = {
    "no_network": Row("This computer has no network connection, so I cannot reach my model.", "",
                      "Try again once the network is back."),
    "dns": Row("The name of my model's server cannot be looked up.", "resolvectl status",
               "Trying again in a few minutes can help."),
    "unreachable": Row("I cannot reach my model's server.", "sarah_ctl.py doctor",
                       "Trying again in a few minutes can help."),
    "timeout": Row("My model did not answer in time.", "", "Trying again now can help."),
    "server_down": Row("The model server on this computer is not answering.", "sarah_ctl.py doctor",
                       "Trying again helps once the server runs."),
    "server_error": Row("My model's server failed on this request.", "", "Trying again in a few minutes can help."),
    "ollama_signed_out": Row("This computer's Ollama is not signed in for the cloud model.",
                             "ollama signin", _NOT_UNTIL),
    "ollama_key": Row("The Ollama Cloud key is missing or was refused.", "sarah_ctl.py ollama-key", _NOT_UNTIL),
    "codex_signed_out": Row("The OpenAI sign-in from Codex is missing or has expired.", "codex login", _NOT_UNTIL),
    "hermes_signed_out": Row("The OpenAI sign-in from Hermes is missing or has expired.",
                             "hermes auth add openai-codex", _NOT_UNTIL),
    "usage_limit": Row("My model's usage limit was reached.", "sarah_ctl.py usage",
                       "Trying again helps later, when the provider resets the limit."),
    "model_missing": Row("The configured model is not there.", "sarah_ctl.py model",
                         "Trying again will not help until the model is installed or changed."),
    "no_model": Row("No model is configured.", _USE, _NOT_UNTIL),
    "blocked": Row("The configured model route is not supported, so nothing is sent to it.", _USE, _NOT_UNTIL),
    "unfinished": Row("My model did not finish its reply.", "", "Trying again now can help."),
    "stopped": Row("The operator stopped me.", "sarah_ctl.py resume", "Trying again helps after that."),
    "owner_limit": Row("The daily request limit you set is reached.", "sarah_ctl.py usage limit",
                       "It starts again tomorrow."),
    "autonomous_limit": Row("The daily limit for my own thinking is reached.", "sarah_ctl.py usage limit",
                            "It starts again tomorrow."),
    "paused": Row("My own thinking is paused after a usage-limit answer.", "sarah_ctl.py usage",
                  "It tries again by itself when the pause ends."),
    "not_countable": Row("Model use cannot be counted, so your limit cannot be kept.", "sarah_ctl.py usage",
                         "Trying again will not help until the usage file can be written."),
    "spare_game": Row("A game has the graphics card, so the model on this computer stays out of its way.",
                      "sarah_ctl.py voice-model status", "Trying again helps once the game or the outage is over."),
    "spare_memory": Row("Too little memory is free for the model on this computer.", "sarah_ctl.py voice-model status",
                        "Trying again helps once memory is free."),
    "spare_unknown": Row("I cannot tell how much graphics memory is free, so I leave the card alone.",
                         "sarah_ctl.py voice-model status", "Trying again will not help until nvidia-smi answers."),
    "spare_down": Row("The model on this computer does not answer either.", "sarah_ctl.py voice-model status",
                      "Trying again in a few minutes can help."),
    "other": Row("The request to my model failed.", "sarah_ctl.py doctor --live", "Trying again may help."),
}

NAMED = {
    llmClient.UNAUTHORIZED: "ollama_signed_out",
    llmClient.CODEX_SIGNED_OUT: "codex_signed_out",
    llmClient.HERMES_SIGNED_OUT: "hermes_signed_out",
    llmClient.OLLAMA_KEY_REFUSED: "ollama_key",
    llmClient.USAGE_LIMIT: "usage_limit",
    llmClient.SPARE_GAME: "spare_game",
    llmClient.SPARE_MEMORY: "spare_memory",
    llmClient.SPARE_UNKNOWN: "spare_unknown",
    llmClient.SPARE_DOWN: "spare_down",
    usage.ALL_LIMIT: "owner_limit",
    usage.AUTONOMOUS_LIMIT: "autonomous_limit",
    usage.PAUSED: "paused",
    usage.NOT_COUNTABLE: "not_countable",
}

_SIGN_INS = {"ollama-cloud": "ollama_key", "openai-codex": "codex_signed_out", "hermes": "hermes_signed_out"}
_HOSTS = {"ollama-cloud": llmClient.OLLAMA_CLOUD_URL, "openai-codex": llmClient.CODEX_URL,
          "hermes": llmClient.CODEX_URL}
_STATUS = re.compile(r": (\d{3}) (?:Client|Server) Error")

_failed = ContextVar("failed_model_reply", default=None)


def say(kind: str, step: bool = True) -> str:
    row = ROWS[kind]
    command = f'Next: "{row.step}".' if step and row.step else ""
    return " ".join(filter(None, (row.sentence, command, row.again)))


def _has_network() -> bool:
    """Whether there is a default route; reads the kernel's table and sends nothing."""
    for path, default in (("/proc/net/route", lambda f: f[1] == "00000000"),
                          ("/proc/net/ipv6_route", lambda f: f[0] == "0" * 32 and f[1] == "00" and f[-1] != "lo")):
        try:
            with open(path, encoding="ascii") as table:
                if any(default(line.split()) for line in table if len(line.split()) > 3):
                    return True
        except OSError:
            continue
    return False


def _unreached(client) -> str:
    url = _HOSTS.get(client.api_type)
    if url is None:
        return "server_down"
    if not _has_network():
        return "no_network"
    try:
        socket.getaddrinfo(urlsplit(url).hostname, 443)
    except OSError:
        return "dns"
    return "unreachable"


def _by_status(status: int, client) -> str:
    if status == 404:
        return "model_missing"
    if status in (401, 403):
        return _SIGN_INS.get(client.api_type, "ollama_signed_out")
    return "server_error" if status >= 500 else "other"


def unanswered(reply) -> bool:
    """A failure another voice model can stand in for: no connection, no answer or a server
    error. A refusal, sign-in or limit is not one."""
    if not isinstance(reply, str) or not reply.startswith("Error:") or reply in NAMED:
        return False
    found = _STATUS.search(reply)
    return "timed out" in reply or "Failed to connect" in reply or bool(found) and int(found[1]) >= 500


def classify(reply: str, client) -> str:
    """The row for a failed reply from this client."""
    if reply in NAMED:
        return NAMED[reply]
    if reply.startswith(operator_stop.PREFIX):
        return "stopped"
    if not client.model.strip():
        return "no_model"
    if client.route == "unsupported":
        return "blocked"
    if "timed out" in reply:
        return "timeout"
    if "Failed to connect" in reply:
        return _unreached(client)
    if "did not finish" in reply:
        return "unfinished"
    found = _STATUS.search(reply)
    return _by_status(int(found[1]), client) if found else "other"


def state(client, signed: str = "") -> str | None:
    """What the configuration alone shows is wrong; nothing is contacted. `signed`: the
    sign-in status, if the caller looked it up."""
    if not client.model.strip():
        return "no_model"
    if client.route == "unsupported":
        return "blocked"
    if signed.startswith(("missing", "expired (")):
        return _SIGN_INS.get(client.api_type)
    if client.api_type == "ollama-cloud" and not ollama_key.read():
        return "ollama_key"
    return NAMED.get(usage.held(client))


def probe_kind(result: str, client, signed: str = "") -> str | None:
    """The row for what `LLMClient.probe` found, or None when the route is ready."""
    if result == "ok":
        return None
    if result == "missing":
        return "model_missing"
    if result == "signed_out":
        return "ollama_key" if client.api_type == "ollama-cloud" else "ollama_signed_out"
    if signed.startswith(("missing", "expired (")):
        return _SIGN_INS[client.api_type]
    return _unreached(client)


HOLD_S = 60.0


def _held(ask, client):
    """A cloud voice that could not be reached is left alone for a while: the same answer, unasked."""
    lost = {"until": 0.0, "reply": ""}

    async def asked(*args, **kwargs):
        if time.monotonic() < lost["until"]:
            return lost["reply"]
        reply = await ask(*args, **kwargs)
        if unanswered(reply) and getattr(client, "route", "") == "cloud":
            lost.update(until=time.monotonic() + HOLD_S, reply=reply)
        return reply
    return asked


def watch(client):
    """Remember, per request, the reply this client failed with."""
    def noting(ask):
        async def asked(*args, **kwargs):
            reply = await ask(*args, **kwargs)
            failed = isinstance(reply, str) and reply.startswith(("Error:", operator_stop.PREFIX))
            _failed.set(reply if failed else None)
            return reply
        return asked

    for name in ("generate_decision", "generate_response"):
        if ask := getattr(client, name, None):
            setattr(client, name, noting(_held(ask, client) if name == "generate_response" else ask))
    return client


def forget() -> None:
    _failed.set(None)


def failed() -> bool:
    """Whether the last request to the model failed."""
    return _failed.get() is not None


def explain(client, step: bool = True, reply: str = "") -> str | None:
    """The plain words for why there is no answer, or None if there is one."""
    if (lost := _failed.get()) is not None:
        return say(classify(lost, client), step)
    return say("stopped", step) if str(reply).startswith(operator_stop.PREFIX) else None
