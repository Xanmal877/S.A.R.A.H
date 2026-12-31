"""Load an unpacked snapshot with Sarah's own loaders, in a child process whose state root
is the scratch folder. Run as a module, it reads SARAH_STATE_DIR."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys

from modules import restore_drill
from modules.memory.json_file_store import state_root
from modules.snapshot import Refused

TIMEOUT_S = 120


def run(scratch: Path) -> None:
    try:
        child = subprocess.run(
            [sys.executable, "-B", "-m", __spec__.name], cwd=Path(__file__).resolve().parents[2],
            env={**os.environ, "SARAH_STATE_DIR": str(scratch), "HOME": str(scratch)},
            capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise Refused("checking it took too long") from None
    if child.returncode:
        lines = [line for line in child.stdout.splitlines() if line.startswith("FAILED") or ": FAILED" in line]
        said = (lines or child.stderr.strip().splitlines()[-1:] or ["no report"])[0]
        raise Refused(f"her own loaders do not accept it: {said[:200]}")


def _render() -> None:
    """What a prompt reads from the stores, for every person in them."""
    from modules.context import assemble_character_context
    from modules.soul.identity_state.identity_state import active_character_id, active_person_id
    from modules.soul.person_profiles.person_profile import PersonProfileStore

    for folder in (state_root() / "state").iterdir():
        active_character_id.set(folder.name)
        people = [row["person_id"] for row in PersonProfileStore(folder.name).list_profiles()]
        for person in [None, "local:operator", *people]:
            active_person_id.set(person)
            assemble_character_context(local_model=True, request="what do you know")


def main() -> int:
    report = io.StringIO()
    with contextlib.redirect_stdout(report):
        code = restore_drill.main()
    print(report.getvalue())
    if not code:
        try:
            _render()
        except Exception as e:  # noqa: BLE001 - any failure to load is the finding
            print(f"FAILED: {type(e).__name__}: {e}")
            return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
