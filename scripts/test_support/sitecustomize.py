"""Test processes only: nothing leaves this machine and no model port answers."""
import errno
import os
import socket

MODEL_PORTS = (11434, 8080, 8090)
LOG = os.environ.get("SARAH_NET_LOG")
_connect, _connect_ex = socket.socket.connect, socket.socket.connect_ex
_sendto, _sendmsg = socket.socket.sendto, socket.socket.sendmsg
_getaddrinfo = socket.getaddrinfo
_local_names = {None, "", "localhost", "ip6-localhost", socket.gethostname()}


def _refuse(target):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as log:
            log.write(f"{target}\n")
    raise OSError(errno.ENETUNREACH, f"network blocked by test guard: {target}")


def _check(sock, address):
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    host, port = address[0], address[1]
    loopback = host in ("::1", "localhost") or host.startswith("127.")
    if not loopback or port in MODEL_PORTS:
        _refuse(f"{host}:{port}")


def _numeric(host):
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.inet_pton(family, host.split("%")[0])
            return True
        except OSError:
            pass
    return False


def connect(sock, address):
    _check(sock, address)
    return _connect(sock, address)


def connect_ex(sock, address):
    _check(sock, address)
    return _connect_ex(sock, address)


def sendto(sock, data, *args):
    _check(sock, args[-1])
    return _sendto(sock, data, *args)


def sendmsg(sock, buffers, *args):
    if len(args) == 3 and args[2] is not None:
        _check(sock, args[2])
    return _sendmsg(sock, buffers, *args)


def getaddrinfo(host, *args, **kwargs):
    name = host.decode() if isinstance(host, bytes) else host
    if name not in _local_names and not _numeric(name):
        try:
            _refuse(f"lookup of {name}")
        except OSError as blocked:
            raise socket.gaierror(socket.EAI_NONAME, blocked.strerror) from None
    return _getaddrinfo(host, *args, **kwargs)


socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
socket.socket.sendto, socket.socket.sendmsg = sendto, sendmsg
socket.getaddrinfo = getaddrinfo
