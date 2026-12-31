#!/usr/bin/env python3
"""Run every tests/test_*.py file in its own process, several at once (#123)."""
import argparse
import collections
import concurrent.futures
import fnmatch
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

SUPPORT = Path(__file__).resolve().parent / "test_support"
TIMINGS = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "sarah-test-times.json"
RUNNING = set()
LOCK = threading.Lock()
STOPPING = threading.Event()


def _descendants(pid):
    parents = collections.defaultdict(list)
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text(errors="replace").rsplit(")", 1)[1].split()
        except OSError:
            continue
        parents[int(fields[1])].append(int(stat.parent.name))
    found = [pid]
    for current in found:
        found.extend(parents[current])
    return found[1:]


def _kill_tree(process):
    """The process, its group and any descendant that left the group."""
    escaped = _descendants(process.pid) if process.poll() is None else []
    for target, send in [(process.pid, os.killpg), *((pid, os.kill) for pid in escaped)]:
        try:
            send(target, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _environment(home):
    return {
        "HOME": str(home), "SARAH_STATE_DIR": str(home / ".sarah"), "TMPDIR": str(home),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(SUPPORT),
        "SARAH_NET_LOG": str(home / "network-attempts"),
    }


def _child(root, mode, pattern, work, timeout):
    """Start one test process. Returns its report, or the reason there is none."""
    home = Path(tempfile.mkdtemp(prefix="h-", dir=work))
    log, out = work / f"{mode}-{pattern}.log", home / "report.json"
    command = [sys.executable, "-B", str(SUPPORT / "child.py"), mode, pattern, str(out)]
    started = time.monotonic()
    with open(log, "wb") as output:
        with LOCK:
            if STOPPING.is_set():
                return {"broken": "interrupted", "seconds": 0, "log": log}
            process = subprocess.Popen(
                command, cwd=root, env=_environment(home), stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            RUNNING.add(process)
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            _kill_tree(process)
            process.wait()
            with LOCK:
                RUNNING.discard(process)
    report = _report(out, code, timeout)
    shutil.rmtree(home, ignore_errors=True)
    return {**report, "seconds": time.monotonic() - started, "log": log}


def _report(out, code, timeout):
    if code is None:
        return {"broken": f"hung: killed after {timeout:g} s"}
    try:
        report = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"broken": f"died with exit code {code} before reporting"}
    if code != (1 if report.get("failed") else 0):
        return {"broken": f"died with exit code {code} after reporting"}
    return report


def _stop(number, _frame):
    STOPPING.set()
    with LOCK:
        for process in RUNNING:
            _kill_tree(process)
    raise SystemExit(128 + number)


def _read_timings():
    try:
        return dict(json.loads(TIMINGS.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return {}


def _save_timings(seconds):
    try:
        TIMINGS.parent.mkdir(parents=True, exist_ok=True)
        draft = TIMINGS.with_name(f"{TIMINGS.name}.{os.getpid()}")
        draft.write_text(json.dumps({**_read_timings(), **seconds}), encoding="utf-8")
        os.replace(draft, TIMINGS)
    except OSError as error:
        print(f"timings not saved: {error}", file=sys.stderr)


def _run_files(args, files, work):
    known = _read_timings()
    order = sorted(files, key=lambda name: -known.get(name, float("inf")))
    root, timeout = args.root, args.file_timeout
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        listing = pool.submit(_child, root, "list", args.pattern, work, timeout)
        running = {name: pool.submit(_child, root, "run", name, work, timeout) for name in order}
        return listing.result(), {name: future.result() for name, future in running.items()}


def _judge(listing, reports):
    """Every reason the run is not a pass, as (kind, line)."""
    problems, ran = [], collections.Counter()
    for name, report in sorted(reports.items()):
        if "broken" in report:
            problems.append(("files", f"{name}: {report['broken']}"))
            continue
        ran.update(report["ran"])
        if not report["ran"] and not report["failed"]:
            problems.append(("files", f"{name}: ran no test"))
        problems.extend((kind, f"{name}: {test or 'outside any test'}: {line}")
                        for kind, test, line in report["failed"])
    if "broken" in listing:
        problems.append(("discovery", f"discovery {listing['broken']}"))
        return problems, ran
    expected = collections.Counter(listing["ids"])
    for kind, difference in (("not run", expected - ran), ("not discovered", ran - expected)):
        problems.extend((kind, f"{test}: {kind}") for test in sorted(difference.elements()))
    if not expected:
        problems.append(("discovery", "discovery found no test"))
    return problems, ran


def _print(problems, ran, reports, elapsed, work):
    for _, line in problems:
        print(line[:300])
    if problems:
        print(f"logs: {work}")
    print("slowest files:")
    for name in sorted(reports, key=lambda item: -reports[item]["seconds"])[:10]:
        print(f"  {reports[name]['seconds']:7.1f} s  {name}")
    print(f"Ran {sum(ran.values())} tests in {elapsed:.1f} s")
    counts = collections.Counter(kind for kind, _ in problems)
    skipped = sum(report.get("skipped", 0) for report in reports.values())
    if problems:
        print(f"FAILED ({', '.join(f'{kind}={count}' for kind, count in counts.items())})")
    else:
        print(f"OK (skipped={skipped})" if skipped else "OK")


def _arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p", "--pattern", default="test*.py", help="file name pattern")
    parser.add_argument("-j", "--jobs", type=int,
                        default=max(1, min(6, (os.cpu_count() or 2) // 2)))
    parser.add_argument("--file-timeout", type=float, default=300, help="seconds per file")
    parser.add_argument("--root", type=Path, default=SUPPORT.parents[1], help="checkout to test")
    args = parser.parse_args()
    if args.jobs < 1 or args.file_timeout <= 0:
        parser.error("--jobs and --file-timeout must be positive")
    return args


def main():
    args = _arguments()
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, _stop)
    os.nice(10)
    started = time.monotonic()
    files = sorted(path.name for path in (args.root / "tests").glob("test_*.py")
                   if fnmatch.fnmatch(path.name, args.pattern))
    work = Path(tempfile.mkdtemp(prefix="sarah-tests-"))
    listing, reports = _run_files(args, files, work)
    problems, ran = _judge(listing, reports)
    _save_timings({name: round(report["seconds"], 2) for name, report in reports.items()
                   if "broken" not in report})
    _print(problems, ran, reports, time.monotonic() - started, work)
    if not problems:
        shutil.rmtree(work, ignore_errors=True)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
