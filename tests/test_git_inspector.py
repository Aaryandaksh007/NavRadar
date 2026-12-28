"""Tests for the native git inspector."""

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import ODD_NAMES, GitRepoFactory

from navradar.git_inspector import GitNotFoundError, ensure_git_available, inspect_git
from navradar.models import RepoState


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, encoding="utf-8"
    )
    return result.stdout.strip()


def test_ensure_git_available(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert Path(ensure_git_available()).name == "git"
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(GitNotFoundError):
        ensure_git_available()


def test_clean_repo(git_repo_factory: GitRepoFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_COMMITTER_DATE", "1700000000 +0530")
    repo = git_repo_factory(files={"a.txt": "a"})
    status = inspect_git(repo)
    assert status.state is RepoState.CLEAN
    assert not status.is_dirty
    assert status.branch == "main"
    assert status.commit_hash == git(repo, "rev-parse", "--short", "HEAD")
    assert status.commit_message == "initial commit"
    assert status.last_commit_at == datetime.fromtimestamp(1700000000, UTC)
    assert status.remote_url is None
    assert (status.ahead, status.behind) == (0, 0)
    assert status.error_message is None


def test_staged_modified_and_untracked(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory(files={"a.txt": "a", "b.txt": "b", "both.txt": "x"})
    (repo / "a.txt").write_text("changed")
    (repo / "both.txt").write_text("staged")
    (repo / "new.txt").write_text("new")
    git(repo, "add", "both.txt", "new.txt")
    (repo / "both.txt").write_text("staged, then changed")
    git(repo, "mv", "b.txt", "renamed.txt")
    (repo / "untracked file.txt").write_text("u")

    status = inspect_git(repo)
    assert status.state is RepoState.DIRTY
    assert status.staged_count == 3  # both.txt, new.txt, the rename
    assert status.modified_count == 2  # a.txt, both.txt
    assert status.untracked_count == 1


def test_merge_conflict_counts_as_modified(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory(files={"a.txt": "base"})
    git(repo, "switch", "-c", "other")
    (repo / "a.txt").write_text("other")
    git(repo, "commit", "-am", "other")
    git(repo, "switch", "main")
    (repo / "a.txt").write_text("main")
    git(repo, "commit", "-am", "main")
    with pytest.raises(subprocess.CalledProcessError):
        git(repo, "merge", "other")

    status = inspect_git(repo)
    assert status.state is RepoState.DIRTY
    assert status.modified_count == 1


def test_detached_head(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory(files={"a.txt": "a"})
    git(repo, "checkout", "--detach")
    status = inspect_git(repo)
    assert status.state is RepoState.DETACHED
    assert status.branch is None
    assert status.commit_hash
    assert not status.is_dirty

    (repo / "a.txt").write_text("changed")
    status = inspect_git(repo)
    assert status.state is RepoState.DETACHED
    assert status.is_dirty


def test_empty_repo(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory(commit=False)
    status = inspect_git(repo)
    assert status.state is RepoState.CLEAN
    assert status.branch == "main"
    assert status.commit_hash is None
    assert status.last_commit_at is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("git@example.com:me/repo.git", "git@example.com:me/repo.git"),
        ("https://example.com/me/repo.git", "https://example.com/me/repo.git"),
        ("https://me:s3cret@example.com/me/repo.git", "https://example.com/me/repo.git"),
    ],
)
def test_remote_url(git_repo_factory: GitRepoFactory, url: str, expected: str) -> None:
    repo = git_repo_factory()
    git(repo, "remote", "add", "origin", url)
    assert inspect_git(repo).remote_url == expected


def test_ahead_and_behind(git_repo_factory: GitRepoFactory) -> None:
    remote = git_repo_factory("remote.git", bare=True, commit=False)
    repo = git_repo_factory()
    git(repo, "commit", "--allow-empty", "-m", "upstream only")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-u", "origin", "main")
    git(repo, "reset", "--hard", "HEAD~1")
    git(repo, "commit", "--allow-empty", "-m", "local 1")
    git(repo, "commit", "--allow-empty", "-m", "local 2")

    status = inspect_git(repo)
    assert (status.ahead, status.behind) == (2, 1)
    assert status.state is RepoState.CLEAN
    assert status.remote_url == str(remote)


def test_bare_repo(git_repo_factory: GitRepoFactory) -> None:
    bare = git_repo_factory("remote.git", bare=True, commit=False)
    status = inspect_git(bare)
    assert status.state is RepoState.BARE
    assert status.branch == "main"
    assert status.commit_hash is None

    git(git_repo_factory(), "push", str(bare), "main")
    assert inspect_git(bare).commit_message == "initial commit"


def test_missing_path_is_an_error(tmp_path: Path) -> None:
    status = inspect_git(tmp_path / "nope")
    assert status.state is RepoState.ERROR
    assert status.error_message


def test_broken_repo_does_not_report_its_parent(git_repo_factory: GitRepoFactory) -> None:
    parent = git_repo_factory()
    broken = parent / "broken"
    (broken / ".git").mkdir(parents=True)
    status = inspect_git(broken)
    assert status.state is RepoState.ERROR
    assert "not a git repository" in (status.error_message or "")


def test_timeout_and_missing_binary_are_errors(
    git_repo_factory: GitRepoFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = git_repo_factory()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    assert "could not run git" in (inspect_git(repo).error_message or "")

    fake_git = bin_dir / "git"
    fake_git.write_text("#!/bin/sh\nexec /bin/sleep 5\n")
    fake_git.chmod(0o755)
    status = inspect_git(repo, timeout=0.1)
    assert status.state is RepoState.ERROR
    assert "timed out" in (status.error_message or "")


def test_inherited_git_dir_is_ignored(
    git_repo_factory: GitRepoFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = git_repo_factory("one")
    other = git_repo_factory("two")
    git(other, "switch", "-c", "elsewhere")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert inspect_git(repo).branch == "main"


def test_inspection_changes_nothing_and_runs_no_repo_hooks(
    git_repo_factory: GitRepoFactory, tmp_path: Path
) -> None:
    repo = git_repo_factory(files={"a.txt": "a"})
    marker = tmp_path / "ran"
    git(repo, "config", "core.fsmonitor", f"touch '{marker}'; false")
    # A stale mtime makes a plain "git status" rewrite the index.
    os.utime(repo / "a.txt", (1, 1))
    index = repo / ".git" / "index"
    before = (index.read_bytes(), index.stat().st_mtime_ns)

    assert inspect_git(repo).state is RepoState.CLEAN
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before
    assert not marker.exists()


@pytest.mark.parametrize("name", ODD_NAMES, ids=ascii)
def test_odd_paths(git_repo_factory: GitRepoFactory, name: str) -> None:
    repo = git_repo_factory(name, files={"a.txt": "a"})
    (repo / name).write_text("x")
    status = inspect_git(repo)
    assert status.state is RepoState.DIRTY
    assert status.untracked_count == 1


def test_unicode_branch_and_commit_message(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory()
    git(repo, "switch", "-c", "ветка/ü")
    git(repo, "commit", "--allow-empty", "-m", "añadir ✓ 🚀")
    status = inspect_git(repo)
    assert status.branch == "ветка/ü"
    assert status.commit_message == "añadir ✓ 🚀"


def test_undecodable_commit_message(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory()
    # "git commit" would convert the message, so write the commit object directly.
    commit = subprocess.run(
        ["git", "cat-file", "commit", "HEAD"], cwd=repo, check=True, capture_output=True
    ).stdout.replace(b"initial commit", b"caf\xe9")
    commit_hash = subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
        cwd=repo,
        input=commit,
        check=True,
        capture_output=True,
    ).stdout.decode()
    git(repo, "reset", "-q", "--hard", commit_hash.strip())
    assert inspect_git(repo).commit_message == "caf\ufffd"


def test_legacy_commit_encoding_is_converted(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory()
    subprocess.run(
        ["git", "-c", "i18n.commitEncoding=ISO-8859-1", "commit", "--allow-empty", "-F", "-"],
        cwd=repo,
        input=b"caf\xe9",
        check=True,
        capture_output=True,
    )
    assert inspect_git(repo).commit_message == "café"


def test_missing_objects_are_an_error(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory()
    for path in (repo / ".git" / "objects").glob("??/*"):
        path.unlink()
    status = inspect_git(repo)
    assert status.state is RepoState.ERROR
    assert status.error_message
