"""A generation that can be cut off (#197): its connection is closed, nothing of it is kept or said, and
the next request works. Cancelling the caller cuts it; so do the operator's stop and the reasons in `unless`."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import socket
import threading

import requests
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from modules import operator_stop

CUT_OFF = "Error: the request was cut off."
EVERY_S = 0.2
CLOSE_S = 0.5

_current = ContextVar("cut", default=None)


class Cut:
    def __init__(self):
        self.why, self.reasons, self._sockets, self._lock = "", [], [], threading.Lock()

    def add(self, sock) -> None:
        with self._lock:
            self._sockets.append(sock)
            if self.why:
                _close(sock)

    def now(self, why: str) -> None:
        with self._lock:
            self.why = self.why or why
            for sock in self._sockets:
                _close(sock)


def _close(sock) -> None:
    """The plain socket's shutdown wakes the reading thread, TLS or not."""
    try:
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
    except (OSError, TypeError):
        pass  # already closed


class _Known:
    def connect(self):
        super().connect()
        if (cut := _current.get()) is not None:
            cut.add(self.sock)


class _Plain(_Known, HTTPConnection):
    pass


class _Secure(_Known, HTTPSConnection):
    pass


class _PlainPool(HTTPConnectionPool):
    ConnectionCls = _Plain


class _SecurePool(HTTPSConnectionPool):
    ConnectionCls = _Secure


class _Adapter(requests.adapters.HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _PlainPool, "https": _SecurePool}


def session() -> requests.Session:
    """A session of one request that takes nothing from the environment and can be cut."""
    made = requests.Session()
    made.trust_env = False
    if mount := getattr(made, "mount", None):  # a stand-in session has no connections to cut
        for scheme in ("http://", "https://"):
            mount(scheme, _Adapter())
    return made


def why() -> str:
    """Why the running request was cut off, or ''."""
    cut = _current.get()
    return cut.why if cut else ""


def result(send) -> str:
    """What `send` gave, or why it was cut off: a half reply is no reply."""
    try:
        reply = send()
    except Exception:
        if not why():
            raise
        reply = ""
    return why() or reply


@contextmanager
def unless(reason):
    """While this holds the running request is cut when `reason()` returns a reply to give instead."""
    cut = _current.get()
    if cut is None:
        yield
        return
    cut.reasons.append(reason)
    try:
        yield
    finally:
        cut.reasons.remove(reason)


def _reason(cut: Cut, stopped_before: bool) -> str:
    if not stopped_before and (stopped := operator_stop.refusal()):
        return stopped
    return next(filter(None, (reason() for reason in list(cut.reasons))), "")


async def run(work, *args) -> str:
    """`work(*args)` in a thread, cut off when the caller is cancelled, he says stop or a reason holds."""
    cut = Cut()
    token = _current.set(cut)
    try:
        task = asyncio.ensure_future(asyncio.to_thread(work, *args))
    finally:
        _current.reset(token)
    task.add_done_callback(lambda done: done.cancelled() or done.exception())
    stopped_before = bool(operator_stop.refusal())
    try:
        while not (await asyncio.wait({task}, timeout=EVERY_S))[0]:
            if found := _reason(cut, stopped_before):
                cut.now(found)
                await asyncio.wait({task}, timeout=CLOSE_S)
                return cut.why
    except asyncio.CancelledError:
        cut.now(CUT_OFF)
        raise
    return task.result()
