#!/usr/bin/env python3
"""Measure a reasoning model on Sarah's real jobs, or compare two saved runs (#102).

Uses the real context and orchestrator in a throwaway state root with fake tools.
"""
import argparse
import asyncio
import contextlib
import json
import logging
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import ollama_key  # noqa: E402
from modules.evals import fit, report, results, rounds, runner, talks, tasks  # noqa: E402
from modules.llmClient import LLMClient  # noqa: E402

API_TYPES = ("ollama", "openai", "ollama-cloud", "hermes", "openai-codex")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model")
    parser.add_argument("--api-type", choices=API_TYPES)
    parser.add_argument("--base-url", default="http://localhost:11434")
    parser.add_argument("--num-ctx", type=int, default=8192)
    parser.add_argument("--group", action="append", choices=(*tasks.GROUPS, tasks.OPINION), help="may be given more than once")
    parser.add_argument("--talks", action="store_true", help="run the multi-turn talks instead of the tasks")
    parser.add_argument("--voice", action="store_true", help="run the 16 voice tasks instead of the tasks")
    parser.add_argument("--rounds", action="store_true", help="run unattended rounds instead of the tasks")
    parser.add_argument("--fit", action="store_true", help="ask once for every tool; resumes with --out")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path, help="write the run as JSON")
    parser.add_argument("--state-dir", type=Path, help="new or empty directory to keep; default is temporary")
    parser.add_argument("--keep", type=Path, metavar="RUN.json", help="save a run's counts for this repository")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("A.json", "B.json"))
    return parser


def _chosen(args) -> tuple:
    if args.talks:
        return talks.evaluate, talks.load() + talks.load(talks.PATH.with_name("remember.json"))
    if args.rounds:
        return rounds.evaluate, rounds.load()
    if args.voice:
        return runner.evaluate, tasks.load(tasks.PATH.with_name("voice_tasks.json"))
    every = tasks.load()
    if args.group and tasks.OPINION in args.group:
        every += tasks.load(tasks.OPINION_PATH)
    return runner.evaluate, [task for task in every if not args.group or task["group"] in args.group]


@contextlib.contextmanager
def _client_key():
    """The key is under the caller's state root: read it before switching, hold it in memory only."""
    key, read = ollama_key.read(), ollama_key.read
    ollama_key.read = lambda: key
    try:
        yield
    finally:
        ollama_key.read = read


def _run(args) -> dict:
    client = LLMClient(base_url=args.base_url, model=args.model, api_type=args.api_type, num_ctx=args.num_ctx)
    if client.route == "unsupported":
        raise ValueError("that model and address are not a supported route")
    with _client_key(), tempfile.TemporaryDirectory(prefix="sarah-eval-") as temporary:
        root = args.state_dir or Path(temporary, "state-root")
        if args.fit:
            run = fit.resume(args.out, args.model, args.api_type)
            return asyncio.run(fit.evaluate(run, client, root, args.out))
        evaluate, chosen = _chosen(args)
        result = asyncio.run(evaluate(chosen, client, root, args.repeat))
    kind = next((name for name in ("talks", "rounds", "voice") if getattr(args, name)), "tasks")
    return {"kind": kind, "model": args.model, "api_type": args.api_type, "repeat": args.repeat,
            "date": results.today(), "code": results.code_version(), **result}


def main(argv=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.compare:
            first, second = (json.loads(path.read_text(encoding="utf-8")) for path in args.compare)
            print(report.compare(first, second))
            return 0
        if args.keep:
            print(f"kept as counts in {results.keep(args.keep)}")
            return 0
        if not args.model or not args.api_type or args.repeat < 1:
            parser.error("--model, --api-type and a positive --repeat are needed, or --keep or --compare")
        if args.talks and args.group:
            parser.error("--group chooses tasks and does not go with --talks")
        if args.rounds and (args.talks or args.group):
            parser.error("--rounds is its own run and does not go with --talks or --group")
        if args.fit and (args.talks or args.rounds or args.voice or args.group or args.repeat != 1):
            parser.error("--fit is its own run: one request per tool")
        if args.voice and (args.talks or args.rounds or args.group):
            parser.error("--voice is its own run and does not go with --talks, --rounds or --group")
        logging.disable(logging.WARNING)
        try:
            found = _run(args)
        finally:
            logging.disable(logging.NOTSET)
        print(fit.render(found) if args.fit else report.render(found))
        if args.out and not args.fit:
            args.out.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
