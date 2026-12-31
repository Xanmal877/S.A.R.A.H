"""Make tests/fixtures/states/<commit>/ with that commit's own code.

    python tests/fixtures/make_states.py [commit ...]

Each commit is checked out into a temporary worktree beside this repository and runs
fill_state.py with a throwaway HOME and state root. The real ~/.sarah is never used."""
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
STATES = HERE / "states"
# One version per state layout, oldest first; see each states/<commit>/expected.json.
COMMITS = ("6a1027d", "4c31591", "8b97643", "a0c7d06", "f9e2812", "19bfa9e", "2376783", "42b8cae")
_LEFT_OUT = (".lock", ".pyc")


def git(*args):
    subprocess.run(["git", "-C", str(REPO), *args], check=True, timeout=300)


def make(commit):
    old = REPO.parent / f"sarah-old-{commit}"
    ours = not old.exists()
    if ours:
        git("worktree", "add", "--quiet", "--detach", str(old), commit)
    try:
        fill(commit, old)
    finally:
        if ours:
            git("worktree", "remove", "--force", str(old))


def fill(commit, old):
    target = STATES / commit
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as home:
        root = Path(home, ".sarah")
        env = {"PATH": os.environ["PATH"], "HOME": home, "SARAH_STATE_DIR": str(root),
               "PYTHONDONTWRITEBYTECODE": "1"}
        subprocess.run([sys.executable, str(HERE / "fill_state.py"), str(target / "expected.json")],
                       cwd=old, env=env, check=True, timeout=120)
        pack(root, target / "state.tar.gz")


def pack(root, archive):
    with tarfile.open(archive, "w:gz") as tar:
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix not in _LEFT_OUT:
                tar.add(path, path.relative_to(root).as_posix(), filter=anonymous)


def anonymous(member):
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    return member


if __name__ == "__main__":
    for name in sys.argv[1:] or COMMITS:
        make(name)
        print(name, "made")
