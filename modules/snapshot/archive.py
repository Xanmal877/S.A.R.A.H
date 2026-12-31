"""A plain USTAR file holding regular files only. Read header by header, so that no tar
extension, link or unpacking path is ever acted on."""
import tarfile

from modules.snapshot import Refused

BLOCK = 512
MAX_BYTES = 512 * 1024 * 1024
MAX_MEMBER = 128 * 1024 * 1024
MAX_MEMBERS = 500


def write(stream, members: dict) -> None:
    check_size(members)
    for name, data in members.items():
        info = tarfile.TarInfo(name)
        info.size, info.mode = len(data), 0o600
        stream.write(info.tobuf(tarfile.USTAR_FORMAT, "utf-8", "strict"))
        stream.write(data + bytes(-len(data) % BLOCK))
    stream.write(bytes(2 * BLOCK))


def check_size(members) -> None:
    if len(members) > MAX_MEMBERS:
        raise Refused("too many files for a snapshot")
    if any(len(data) > MAX_MEMBER for data in members.values()) or sum(map(len, members.values())) > MAX_BYTES:
        raise Refused("too large for a snapshot")


def read(stream) -> dict:
    """{name: bytes} of a file written by write(); Refused for anything else."""
    members, total = {}, 0
    while (header := stream.read(BLOCK)) != bytes(BLOCK):
        info = _header(header)
        total += info.size
        if info.type != tarfile.REGTYPE or info.linkname:
            raise Refused("it holds a link or something that is not a plain file")
        if info.name in members:
            raise Refused("it holds the same file twice")
        if len(members) >= MAX_MEMBERS:
            raise Refused("it holds too many files")
        if not 0 <= info.size <= MAX_MEMBER or total > MAX_BYTES:
            raise Refused("a file in it is too large")
        padded = info.size + -info.size % BLOCK
        data = stream.read(padded)
        if len(data) != padded:
            raise Refused("it is cut off")
        members[info.name] = data[:info.size]
    while rest := stream.read(1 << 20):
        if rest.strip(b"\0"):
            raise Refused("there is data after its end")
    return members


def _header(header):
    try:
        return tarfile.TarInfo.frombuf(header, "utf-8", "strict")
    except (tarfile.TarError, ValueError):
        raise Refused("it is not a snapshot file, or it is damaged or cut off") from None
