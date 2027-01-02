import logging
import os
import subprocess

from modules.projects import git as fixed

logger = logging.getLogger("GitTools")


def _run_git(repo_path: str, args: list, timeout: int = 30, env: dict = None):
    try:
        result = subprocess.run(
            ["git", "-C", repo_path, *args],
            capture_output=True, text=True, timeout=timeout, env=env
        )
        output = (result.stdout + result.stderr).strip()
        if result.returncode != 0:
            return f"Error (code {result.returncode}): {output}"
        return output or "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: git command timed out."
    except Exception as e:
        logger.error(f"git call failed: {e}")
        return f"Error: {e}"


def _look(repo_path: str, args: list):
    """Looking needs no yes, so it runs no program the repository's config or attributes name."""
    listed = _run_git(repo_path, list(fixed.FILTER_NAMES))
    if listed.startswith("Error"):
        return listed
    env = {**os.environ, **fixed.ENV, **fixed.without_filters(listed)}
    return _run_git(repo_path, [*fixed.FIXED[1:], *args], env=env)


def git_status(repo_path: str):
    return _look(repo_path, ["status", "--short", "--branch", "--ignore-submodules=all"])


def git_log(repo_path: str, count: int = 10):
    return _look(repo_path, ["log", f"-{int(count)}", "--oneline"])


def git_diff(repo_path: str, staged: bool = False):
    args = ["diff", "--stat", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]
    if staged:
        args.insert(1, "--staged")
    return _look(repo_path, args)


def git_pull(repo_path: str):
    return _run_git(repo_path, ["pull"], timeout=60)


def git_commit(repo_path: str, message: str, add_all: bool = False):
    """Commits staged (or all, if add_all) changes locally. Does NOT push - pushing is a
    shared/visible action and stays a manual step. Args: repo_path (str), message (str),
    add_all (bool, optional)."""
    if add_all:
        add_result = _run_git(repo_path, ["add", "-A"])
        if add_result.startswith("Error"):
            return add_result
    return _run_git(repo_path, ["commit", "-m", message])
