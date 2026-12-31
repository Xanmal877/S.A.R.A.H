"""The one place speech touches disk: a private folder for the file being
played. A file whose process died before removing it goes at the next start."""
import os
import stat
import tempfile
from pathlib import Path


def folder() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    path = Path(base) / f"sarah-voice-{os.getuid()}"
    path.mkdir(mode=0o700, exist_ok=True)
    found = os.lstat(path)
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
        raise OSError(f"{path} is not a private folder of this user")
    os.chmod(path, 0o700)
    return path


def new_file() -> str:
    handle, path = tempfile.mkstemp(prefix=f"{os.getpid()}-", suffix=".wav", dir=folder())
    os.close(handle)
    return path


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def sweep():
    """Remove what a killed process left behind."""
    try:
        for path in folder().glob("*.wav"):
            pid = path.name.split("-")[0]
            if not pid.isdigit() or not _running(int(pid)):
                path.unlink(missing_ok=True)
    except OSError:
        pass
