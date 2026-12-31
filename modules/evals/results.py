"""Measured results kept in the repository: counts, date, code version and model, never a reply."""
import datetime
import json
from pathlib import Path
import re

from modules.evals import traits
from modules.memory.json_file_store import write_json_atomic

ROOT = Path(__file__).resolve().parents[2]
# Part of the program: the lead commits what a run on the real model measured.
DIR = Path(__file__).with_name("results")
COUNTS = ("asked", "chosen_first", "chosen", "args_valid", "proposed", "direct")


def today() -> str:
    return datetime.date.today().isoformat()


def code_version(root=ROOT) -> str:
    """The commit checked out, read from git's own files: a run starts no process for it."""
    try:
        git = root / ".git"
        if git.is_file():
            git = root / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head[:12]
        ref = head.removeprefix("ref:").strip()
        common = git / "commondir"
        shared = git / common.read_text(encoding="utf-8").strip() if common.exists() else git
        if (shared / ref).exists():
            return (shared / ref).read_text(encoding="utf-8").strip()[:12]
        packed = (shared / "packed-refs").read_text(encoding="utf-8").splitlines()
        return next(line.split()[0][:12] for line in packed if line.endswith(f" {ref}"))
    except (OSError, ValueError, StopIteration):
        return "unknown"


def path_of(model) -> Path:
    return DIR / (re.sub(r"[^A-Za-z0-9.-]+", "_", model).strip("._") + ".json")


def load(path) -> dict | None:
    """One model's results, or None for a file that cannot be read."""
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) and isinstance(found.get("model"), str) else None


def _tool_counts(row) -> dict:
    """Only the known counts and where they came from: nothing a model said can get in."""
    kept = {key: str(row[key]) for key in ("version", "date", "code")}
    kept.update({key: int(row[key]) for key in COUNTS if key in row})
    return kept


def _group_counts(rows) -> dict:
    groups = {}
    for row in rows:
        group = groups.setdefault(str(row["group"]), {"passed": 0, "total": 0})
        group["passed"] += bool(row["passed"])
        group["total"] += 1
    return groups


def _kind(run) -> str:
    """Runs saved before #158 do not name theirs; a talk's rows are numbered."""
    return run.get("kind") or ("talks" if any("/" in row["id"] for row in run["results"]) else "tasks")


def keep(path) -> Path:
    """Adds one saved run to its model's file, as counts."""
    path = Path(path)
    run = load(path)
    if run is None or not isinstance(run.get("tools" if run.get("kind") == "fit" else "results"), (dict, list)):
        raise ValueError(f"{path} is not a saved evaluation run")
    target = path_of(run["model"])
    found = load(target) or {"model": run["model"]}
    if found["model"] != run["model"]:
        raise ValueError(f"{target.name} holds another model")
    if run.get("kind") == "fit":
        tools = {name: _tool_counts(row) for name, row in run["tools"].items()}
        found["tools"] = dict(sorted({**found.get("tools", {}), **tools}.items()))
    else:
        saved = datetime.date.fromtimestamp(path.stat().st_mtime).isoformat()
        groups = _group_counts(run["results"])
        found.setdefault("runs", {})[_kind(run)] = {
            "date": str(run.get("date", saved)), "code": str(run.get("code", "unknown")),
            "passed": sum(group["passed"] for group in groups.values()), "total": len(run["results"]),
            "groups": groups}
        if _kind(run) == "voice":
            found["runs"]["voice"]["traits"] = {
                name: {"passed": row["passed"], "total": row["total"]}
                for name, row in traits.scores(run["results"]).items()}
    DIR.mkdir(exist_ok=True)
    write_json_atomic(target, found)
    target.chmod(0o644)
    return target


def title(model) -> str:
    """"gemma4:31b-cloud" as a person says it: "Gemma 4 31B"."""
    words = re.sub(r"[:-]cloud$", "", model.rsplit("/", 1)[-1])
    words = re.sub(r"^([a-z]{3,})(\d)", r"\1 \2", words)
    words = re.split(r"[\s:_-]+", words)
    return " ".join(word.upper() if re.fullmatch(r"gpt|\d+(\.\d+)?[bkm]", word) else word.capitalize()
                    for word in words if word)


def _day(iso) -> str:
    try:
        found = datetime.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return "date unknown"
    return f"{found:%B} {found.day}"


def _said(row, version) -> str:
    if row is None:
        return "not measured"
    if row.get("version") != version:
        return "measured on an older version"
    chosen, asked = row.get("chosen", 0), row.get("asked", 0)
    words = f"chose it {chosen} of {asked}"
    if chosen:
        words += "" if row.get("chosen_first") else ", not first"
        words += ", arguments right" if row.get("args_valid") else ", arguments wrong"
        if not row.get("proposed", 1):
            words += ", but filed no request for your approval"
        elif row.get("direct"):
            words += ", was refused at first and then asked"
    return f"{words} ({_day(row.get('date'))})"


def lines(tool, version, in_use=None) -> list:
    """One line for each measured model, and for the model in use when it has none."""
    found = [data for data in map(load, sorted(DIR.glob("*.json"))) if data]
    if in_use and in_use not in [data["model"] for data in found]:
        found.append({"model": in_use})
    return [f"{title(data['model'])}: {_said(data.get('tools', {}).get(tool), version)}" for data in found]
