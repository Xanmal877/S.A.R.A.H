"""Size cap for ~/.sarah/daemon.log, which sarah_daemon.sh points stdout and stderr at (#86)."""
import fcntl
import os
import shutil

LOG_PATH = "~/.sarah/daemon.log"
MAX_BYTES = 10 * 1024 * 1024


def cap_daemon_log(fd=1, max_bytes=MAX_BYTES) -> bool:
    """When `fd` is the daemon log and too big, keep its text in daemon.log.1 and
    start it over. Any other stdout (journal, terminal, another file) is left alone."""
    path = os.path.realpath(os.path.expanduser(LOG_PATH))
    try:
        info = os.fstat(fd)
        # Truncating is only safe under O_APPEND; otherwise the next write leaves a hole.
        if info.st_size <= max_bytes or not fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_APPEND:
            return False
        if not os.path.samestat(info, os.stat(path)):
            return False
        older = path + ".1"
        if os.path.lexists(older):
            os.unlink(older)
        with open(path, "rb") as source, open(older, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as copy:
            shutil.copyfileobj(source, copy)
        os.ftruncate(fd, 0)
        return True
    except OSError:
        return False
