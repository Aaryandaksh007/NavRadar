"""Read-only repository inspection through the native ``git`` binary."""

import os
import re
import shutil
import subprocess
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from navradar.models import GitStatus, RepoState

# Inherited variables that would point git at a different repository.
_REPO_ENV_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
)
_URL_CREDENTIALS = re.compile(r"^(https?://)[^/@]*@")


class GitNotFoundError(RuntimeError):
    """The ``git`` executable is not on PATH."""


class _GitError(Exception):
    """A git command failed or timed out."""


def ensure_git_available() -> str:
    """Return the path of the ``git`` executable or raise ``GitNotFoundError``."""
    path = shutil.which("git")
    if path is None:
        raise GitNotFoundError("git executable not found on PATH")
    return path


def inspect_git(repo_path: Path, timeout: float = 5.0) -> GitStatus:
    """Inspect one repository. Failures are returned as ``RepoState.ERROR``.

    ``timeout`` applies to each git command. A detached HEAD is reported as
    ``DETACHED`` even with local changes; use ``is_dirty`` to tell them apart.
    """
    try:
        try:
            output = _git(
                repo_path, timeout, "status", "--porcelain=v2", "--branch", "--ahead-behind"
            )
        except _GitError:
            # "git status" needs a work tree, so it always fails in a bare repo.
            if not _is_bare(repo_path, timeout):
                raise
            return _inspect_bare(repo_path, timeout)

        fields, has_commits = _parse_status(output)
        if has_commits:
            fields |= _last_commit(repo_path, timeout)
        fields["remote_url"] = _remote_url(repo_path, timeout)
        return GitStatus(**fields)
    except _GitError as exc:
        return GitStatus(state=RepoState.ERROR, error_message=str(exc))


def _git(repo_path: Path, timeout: float, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if key not in _REPO_ENV_VARS}
    env["LC_ALL"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    # Never report an enclosing repository when this one's .git is broken.
    env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(os.path.realpath(repo_path))
    command = [
        "git",
        "--no-optional-locks",
        # A repository's own config can name a program to run as its fsmonitor.
        "-c",
        "core.fsmonitor=false",
        "-C",
        str(repo_path),
        *args,
    ]
    try:
        result = subprocess.run(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise _GitError(f"git {args[0]} timed out after {timeout:g}s") from exc
    except OSError as exc:
        raise _GitError(f"could not run git: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        raise _GitError(f"git {args[0]} failed: {detail}")
    return result.stdout


def _parse_status(output: str) -> tuple[dict[str, Any], bool]:
    """Parse porcelain v2 output into model fields and whether HEAD has a commit."""
    branch: str | None = None
    has_commits = True
    ahead = behind = staged = modified = untracked = 0
    # Paths containing newlines are quoted by git, so each entry is one line.
    for line in output.split("\n"):
        kind, _, rest = line.partition(" ")
        if kind == "#":
            key, _, value = rest.partition(" ")
            if key == "branch.oid":
                has_commits = value != "(initial)"
            elif key == "branch.head":
                branch = None if value == "(detached)" else value
            elif key == "branch.ab":
                plus, minus = value.split(" ")
                ahead, behind = int(plus[1:]), int(minus[1:])
        elif kind in ("1", "2"):
            staged += rest[0] != "."
            modified += rest[1] != "."
        elif kind == "u":  # merge conflict
            modified += 1
        elif kind == "?":
            untracked += 1

    if branch is None:
        state = RepoState.DETACHED
    elif staged or modified or untracked:
        state = RepoState.DIRTY
    else:
        state = RepoState.CLEAN
    fields = {
        "state": state,
        "branch": branch,
        "staged_count": staged,
        "modified_count": modified,
        "untracked_count": untracked,
        "ahead": ahead,
        "behind": behind,
    }
    return fields, has_commits


def _last_commit(repo_path: Path, timeout: float) -> dict[str, Any]:
    output = _git(
        repo_path,
        timeout,
        "log",
        "-1",
        "--no-show-signature",
        "--encoding=UTF-8",
        "--format=%h%x1f%ct%x1f%s",
    )
    commit_hash, timestamp, message = output.rstrip("\n").split("\x1f", 2)
    return {
        "commit_hash": commit_hash,
        "commit_message": message,
        "last_commit_at": datetime.fromtimestamp(int(timestamp), UTC),
    }


def _remote_url(repo_path: Path, timeout: float) -> str | None:
    try:
        url = _git(repo_path, timeout, "config", "--get", "remote.origin.url").strip()
    except _GitError:  # exits with 1 when there is no such remote
        return None
    # Tokens embedded in the URL must not reach the cache or exported reports.
    return _URL_CREDENTIALS.sub(r"\1", url) or None


def _is_bare(repo_path: Path, timeout: float) -> bool:
    try:
        return _git(repo_path, timeout, "rev-parse", "--is-bare-repository").strip() == "true"
    except _GitError:
        return False


def _inspect_bare(repo_path: Path, timeout: float) -> GitStatus:
    fields: dict[str, Any] = {"state": RepoState.BARE}
    with suppress(_GitError):  # detached HEAD
        fields["branch"] = _git(repo_path, timeout, "symbolic-ref", "--short", "HEAD").strip()
    with suppress(_GitError):  # no commits yet
        fields |= _last_commit(repo_path, timeout)
    return GitStatus(**fields, remote_url=_remote_url(repo_path, timeout))
