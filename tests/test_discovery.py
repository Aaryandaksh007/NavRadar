"""Tests for repository discovery."""

import os
import subprocess
from pathlib import Path

import pytest
from conftest import GitRepoFactory

from navradar import discovery
from navradar.discovery import discover_repos


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path.resolve() / "root"
    path.mkdir()
    return path


def make_repo(path: Path) -> Path:
    (path / ".git").mkdir(parents=True)
    return path


def test_finds_sibling_and_nested_repos(root: Path) -> None:
    a = make_repo(root / "a")
    b = make_repo(root / "group" / "sub" / "b")
    (root / "empty").mkdir()
    (root / "file.txt").write_text("x")
    assert discover_repos([root]) == [a, b]


def test_prunes_below_a_repo(root: Path) -> None:
    outer = make_repo(root / "outer")
    make_repo(outer / "vendor" / "inner")
    assert discover_repos([root]) == [outer]


def test_root_that_is_a_repo(root: Path) -> None:
    make_repo(root)
    assert discover_repos([root]) == [root]


def test_max_depth(root: Path) -> None:
    shallow = make_repo(root / "a")
    deep = make_repo(root / "x" / "y" / "b")
    assert discover_repos([root], max_depth=0) == []
    assert discover_repos([root], max_depth=2) == [shallow]
    assert discover_repos([root], max_depth=3) == [shallow, deep]


def test_ignore_dirs(root: Path) -> None:
    kept = make_repo(root / "kept")
    make_repo(root / "__pycache__" / "hidden")
    make_repo(root / "nested" / "skip")
    assert discover_repos([root], ignore_dirs={"__pycache__", "skip"}) == [kept]


def test_git_file_marks_a_repo(git_repo_factory: GitRepoFactory) -> None:
    main = git_repo_factory("main")
    worktree = main.parent / "worktree"
    subprocess.run(
        ["git", "worktree", "add", str(worktree)], cwd=main, check=True, capture_output=True
    )
    assert (worktree / ".git").is_file()
    assert discover_repos([main.parent]) == [main.resolve(), worktree.resolve()]


def test_deduplicates_overlapping_roots(root: Path) -> None:
    repo = make_repo(root / "group" / "repo")
    assert discover_repos([root, root, root / "group", repo]) == [repo]


def test_overlapping_root_keeps_its_own_depth_budget(root: Path) -> None:
    repo = make_repo(root / "a" / "b" / "c" / "repo")
    assert discover_repos([root, root / "a" / "b"], max_depth=2) == [repo]


def test_symlinked_dirs_are_skipped_by_default(root: Path, tmp_path: Path) -> None:
    outside = make_repo(tmp_path.resolve() / "outside")
    (root / "link").symlink_to(outside)
    assert discover_repos([root]) == []
    assert discover_repos([root], follow_symlinks=True) == [outside]


def test_symlink_and_target_are_reported_once(root: Path) -> None:
    repo = make_repo(root / "repo")
    (root / "alias").symlink_to(repo)
    assert discover_repos([root], follow_symlinks=True) == [repo]


def test_symlink_loop_terminates(root: Path) -> None:
    repo = make_repo(root / "dir" / "repo")
    (root / "dir" / "loop").symlink_to(root)
    (root / "self").symlink_to(root / "self")
    assert discover_repos([root], max_depth=50, follow_symlinks=True) == [repo]


def test_symlinked_root_is_followed(root: Path, tmp_path: Path) -> None:
    repo = make_repo(root / "repo")
    link = tmp_path / "root-link"
    link.symlink_to(root)
    assert discover_repos([link]) == [repo]


def test_missing_and_file_roots_are_skipped(root: Path) -> None:
    (root / "file").write_text("x")
    assert discover_repos([root / "nope", root / "file"]) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_unreadable_dir_is_skipped(root: Path) -> None:
    repo = make_repo(root / "ok")
    locked = root / "locked"
    make_repo(locked / "repo")
    locked.chmod(0)
    try:
        assert discover_repos([root]) == [repo]
    finally:
        locked.chmod(0o755)


def test_virtual_dirs_are_skipped(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    virtual = root / "virtual"
    hidden = make_repo(virtual / "media" / "repo")
    (root / "link").symlink_to(virtual / "media")
    monkeypatch.setattr(discovery, "_VIRTUAL_DIRS", (virtual,))

    assert discover_repos([root], follow_symlinks=True) == []
    assert discover_repos([virtual]) == []
    # An explicitly requested root below a virtual directory is still searched.
    assert discover_repos([virtual / "media"]) == [hidden]
