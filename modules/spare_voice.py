"""A spare voice on this computer for when the cloud does not answer (#189): only her words
come from somewhere else. It exists only when the owner wrote "spare_voice" into hive_config.json."""
import atexit
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
import logging
import threading
import time
from urllib.parse import urlsplit

import requests

from modules import audit_log, cut, llmClient, recovery, usage
from modules.hive.config import load_config
from modules.llm_server import llama_manager
from modules.system import gpu

logger = logging.getLogger("SpareVoice")

APIS = ("ollama", "openai")
USES = ("main", "spare", "auto")
LIMITS = {"gpu_free_mb": 6000, "ram_free_mb": 4000}
STAY_S = 120
LOOK_S = 30
REFUSED = {"game": llmClient.SPARE_GAME, "memory": llmClient.SPARE_MEMORY, "unknown": llmClient.SPARE_UNKNOWN}
clock = time.monotonic


@dataclass
class Pin:
    local: bool  # what the request was put together for; never changes
    spare: bool = False  # it went over to the spare on the way


_pin = ContextVar("voice_pin", default=None)
_seen = ContextVar("voice_seen_local", default=False)
# loaded: the spare client while a model may be in memory on her behalf.
_state = {"until": 0.0, "speaker": "main", "loaded": None, "used": 0.0, "watch": None}
ONE = threading.Lock()  # one model of this computer works at a time
_wake = threading.Event()


def settings(config: dict | None = None) -> dict | None:
    """The owner's "spare_voice", None when it is absent or not a model on this computer."""
    spare = (load_config() if config is None else config).get("spare_voice")
    if not isinstance(spare, dict) or spare.get("when", "offline") != "offline" or spare.get("api_type") not in APIS:
        return None
    if not all(isinstance(spare.get(key), str) and spare[key].strip() for key in ("model", "base_url")):
        return None
    return spare if client_of(spare).route == "local" else None


def use(spare: dict) -> str:
    return spare.get("use") if spare.get("use") in USES else "auto"


def client_of(spare: dict) -> llmClient.LLMClient:
    keep = f"{STAY_S}s" if spare["api_type"] == "ollama" else None
    return llmClient.LLMClient(base_url=spare["base_url"], model=spare["model"],
                               api_type=spare["api_type"], keep_alive=keep)


def limit(spare: dict, name: str) -> int:
    given = (spare.get("limits") or {}).get(name)
    return given if type(given) is int and given >= 0 else LIMITS[name]


def _held(client) -> tuple[int, int]:
    """(card, RAM) in MB that the spare already holds, so its own weight does not count against it."""
    if client.api_type != "ollama":
        return 0, 0
    names = (client.model, f"{client.model}:latest")
    try:
        rows = client._request_local("GET", client._local_endpoint() + "/api/ps", timeout=3)["models"]
        row = next(row for row in rows if row["name"] in names)
        return row["size_vram"] >> 20, (row["size"] - row["size_vram"]) >> 20
    except (requests.exceptions.RequestException, ValueError, LookupError, TypeError, StopIteration):
        return 0, 0


def _game(spare: dict) -> str | None:
    return llmClient.SPARE_GAME if gpu.game_running(spare.get("yield_to") or ()) else None


def refusal(client, spare: dict) -> str | None:
    """Why the spare may not be used now: his game comes first, and unknown is not allowed."""
    game = gpu.game_running(spare.get("yield_to") or ())
    if game:
        return "game"
    card, ram = gpu.free_mb(), gpu.ram_free_mb()
    if game is None or card is None or ram is None:
        return "unknown"
    need_card, need_ram = limit(spare, "gpu_free_mb"), limit(spare, "ram_free_mb")
    if card >= need_card and ram >= need_ram:
        return None
    held_card, held_ram = _held(client)
    return None if card + held_card >= need_card and ram + held_ram >= need_ram else "memory"


def unload() -> None:
    """Give back what was loaded for her; an openai server only if she started it."""
    client, _state["loaded"] = _state["loaded"], None
    if client is None:
        return
    if client.api_type != "ollama":
        if urlsplit(client.base_url).port == load_config().get("llama_port"):
            llama_manager.stop()
        return
    try:
        client._request_local("POST", client._local_endpoint() + "/api/generate", 10,
                              {"model": client.model, "keep_alive": 0})
    except (requests.exceptions.RequestException, ValueError) as e:
        logger.warning("Could not unload the spare voice model: %s", type(e).__name__)


def look() -> bool:
    """One look at a loaded spare; False once nothing of hers is held."""
    client = _state["loaded"]
    if client is None:
        return False
    spare = settings()
    if spare is None or use(spare) == "main":
        why = "your word"
    elif client.api_type == "ollama" and clock() - _state["used"] >= STAY_S and not ONE.locked():
        _state["loaded"] = None  # keep_alive ran out: the server let it go
        return False
    else:
        why = refusal(client, spare)
    if not why:
        return True
    unload()
    _let_go(why)
    return False


def _watch() -> None:
    while not _wake.wait(LOOK_S):
        if not look():
            break


def _hold(client) -> None:
    _state.update(loaded=client, used=clock())
    watch = _state["watch"]
    if watch is None or not watch.is_alive():
        _state["watch"] = threading.Thread(target=_watch, name="spare-voice-watch", daemon=True)
        _state["watch"].start()


def seeing(send) -> str:
    """The vision model and the spare are never in memory at once."""
    with ONE:
        if _state["loaded"] is not None:
            return "Error: Vision waits while the spare voice model holds the graphics card."
        return send()


atexit.register(unload)


@contextmanager
def borrowed(spare: dict):
    """The spare's client for a run he started himself (the evaluation); unloaded afterwards."""
    client = client_of(spare)
    with ONE:
        if why := refusal(client, spare):
            raise ValueError(REFUSED[why].removeprefix("Error: "))
        try:
            yield client
        finally:
            _state["loaded"] = client
            unload()


def _switch(to: str, why: str) -> None:
    if _state["speaker"] != to:
        _state["speaker"] = to
        audit_log.note("voice.switched", to, why, "runtime")


def _let_go(why: str) -> None:
    _state["until"] = 0.0
    _switch("main", why)


@contextmanager
def pinned(local: bool):
    """One request is voiced where it was put together for, from start to end."""
    token = _pin.set(Pin(local))
    try:
        yield
    finally:
        _pin.reset(token)


def _starts_here(spare: dict) -> bool:
    return use(spare) == "spare" or use(spare) == "auto" and _state["until"] > clock()


class SpareVoice(llmClient.LLMClient):
    """The main client, with the spare behind it. Soul, manner and tools are in the prompt and stay."""

    @property
    def is_local(self) -> bool:
        if pin := _pin.get():
            return pin.local
        spare = settings()
        here = bool(spare) and _starts_here(spare)
        _seen.set(here)
        return here

    def _main(self, prompt: str, decision: bool) -> str:
        reply = super()._sync_generate(prompt, decision)
        if "timed out" in reply and recovery.unanswered(reply):
            reply = super()._sync_generate(prompt, decision)
        return reply

    def _back(self) -> None:
        unload()
        if _state["speaker"] == "spare":
            _let_go("the cloud model answers again")

    def _ask_spare(self, spare: dict, prompt: str, decision: bool) -> tuple[str, str | None]:
        """(reply, why it is not an answer or None)."""
        client = client_of(spare)
        with ONE:
            if why := refusal(client, spare):
                unload()
                _let_go(why)
                return REFUSED[why], why
            _hold(client)
            with cut.unless(lambda: _game(spare)):
                reply = client._sync_generate(prompt, decision)
            _state["used"] = clock()
            if cut.why() == llmClient.SPARE_GAME:
                unload()
                _let_go("game")
        if cut.why():
            return cut.why(), "cut"
        if reply in usage.REFUSALS:
            return reply, "limit"
        if reply.startswith("Error:"):
            _let_go("the spare did not answer")
            return llmClient.SPARE_DOWN, "down"
        _switch("spare", "your word" if use(spare) == "spare" else "the cloud model did not answer")
        return reply, None

    def _sync_generate(self, prompt: str, decision: bool = False) -> str:
        pin = _pin.get()
        here = pin.local if pin else _seen.get()
        _seen.set(False)
        spare = settings()
        if spare is None:
            return llmClient.SPARE_DOWN if here else self._main(prompt, decision)
        way, lost = use(spare), False
        if not here:
            if way == "main":
                self._back()
                return self._main(prompt, decision)
            if way == "auto" and not (pin and pin.spare) and _state["until"] <= clock():
                reply = self._main(prompt, decision)
                if cut.why():
                    return reply
                if not recovery.unanswered(reply):
                    self._back()
                    return reply
                _state["until"], lost = clock() + STAY_S, True
        answer, why = self._ask_spare(spare, prompt, decision)
        if why == "cut":
            return answer
        if why is None:
            if pin:
                pin.spare = True
        elif not (here or lost or way == "spare"):
            reply = self._main(prompt, decision)
            return answer if recovery.unanswered(reply) else reply
        return answer


def speaker(spare: dict) -> tuple[str, str]:
    """("main" or "spare", why), from his word and the last switch any process wrote down."""
    if llmClient.LLMClient.from_node_config().route != "cloud":
        return "main", "the main model is already on this computer"
    if use(spare) != "auto":
        return use(spare), "your word"
    rows = [row for row in audit_log.records() if row["event"] == "voice.switched"]
    if not rows:
        return "main", "it has not needed the spare"
    at = datetime.fromisoformat(rows[-1]["time"])
    if rows[-1]["subject"] != "spare":
        return "main", f"{rows[-1]['result']}, {at:%H:%M}"
    if (datetime.now().astimezone() - at).total_seconds() < STAY_S:
        return "spare", rows[-1]["result"]
    return "main", f"it is tried again with the next request; the spare took over at {at:%H:%M}"


def _readings(spare: dict) -> list[str]:
    known = lambda value: "unknown" if value is None else f"{value} MB"
    game = {True: "yes", False: "no", None: "unknown"}[gpu.game_running(spare.get("yield_to") or ())]
    return [f"card memory free: {known(gpu.free_mb())} (needs {limit(spare, 'gpu_free_mb')} MB)",
            f"RAM free: {known(gpu.ram_free_mb())} (needs {limit(spare, 'ram_free_mb')} MB)",
            f"game running: {game}"]


def status_lines() -> list[str]:
    """What `voice-model status` says; reads this computer only, contacts no model server."""
    spare = settings()
    if spare is None:
        return ['voice now: the main model', 'spare voice: none (there is no usable "spare_voice" in hive_config.json)']
    who, why = speaker(spare)
    voice = f"the spare, {spare['model']}" if who == "spare" else "the main model"
    return [f"voice now: {voice}", f"why: {why}",
            f"spare voice: {spare['model']} via {spare['api_type']}, use {use(spare)}", *_readings(spare)]


def line() -> str | None:
    """The same in one line for doctor and the panel; None without a spare."""
    return None if settings() is None else "; ".join(status_lines())


def joined(config: dict, given: dict) -> llmClient.LLMClient | None:
    """The node's client with its spare; only a cloud model has one."""
    if settings(config) is None:
        return None
    client = SpareVoice(**given)
    return client if client.route == "cloud" else None
