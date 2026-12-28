"""Tests for the storage analyzer, using ``du`` as an independent reference."""

import os
import subprocess
from pathlib import Path

import pytest
from conftest import ODD_NAMES, GitRepoFactory

from navradar.storage import analyze_storage

ARTIFACTS = {"node_modules", ".venv", "dist", "build"}


def du(path: Path) -> int:
    output = subprocess.run(
        ["du", "-s", "--block-size=1", str(path)], check=True, capture_output=True
    ).stdout
    return int(output.split()[0])


def write(path: Path, size: int = 10_000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(b"x" * size)
        handle.flush()
        os.fsync(handle.fileno())  # settle st_blocks on delayed-allocation filesystems
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    write(path / ".git" / "objects" / "pack", 50_000)
    write(path / "src" / "main.py")
    return path


def test_total_and_git_dir(repo: Path) -> None:
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.total_bytes == du(repo)
    assert usage.git_dir_bytes == du(repo / ".git")
    assert 0 < usage.git_dir_bytes < usage.total_bytes
    assert usage.artifacts == {}


def test_real_repository(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory(files={"a.txt": "a"})
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.total_bytes == du(repo)
    assert usage.git_dir_bytes == du(repo / ".git")


def test_artifacts_are_summed_by_name_at_any_depth(repo: Path) -> None:
    write(repo / "node_modules" / "pkg" / "index.js", 30_000)
    write(repo / "packages" / "web" / "node_modules" / "lib.js")
    write(repo / "dist" / "out.js")
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.artifacts == {
        "dist": du(repo / "dist"),
        "node_modules": du(repo / "node_modules") + du(repo / "packages" / "web" / "node_modules"),
    }
    assert usage.total_bytes == du(repo)


def test_nested_artifact_counts_towards_the_outer_one(repo: Path) -> None:
    write(repo / "node_modules" / "pkg" / "dist" / "index.js")
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.artifacts == {"node_modules": du(repo / "node_modules")}


def test_names_inside_git_dir_and_plain_files_are_not_artifacts(repo: Path) -> None:
    write(repo / ".git" / "refs" / "heads" / "build" / "x")
    write(repo / "dist")
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.artifacts == {}
    assert usage.git_dir_bytes == du(repo / ".git")


def test_git_file_of_a_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "worktree"
    git_file = write(repo / ".git")
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.git_dir_bytes == du(git_file)


def test_hardlinks_count_once(repo: Path) -> None:
    original = write(repo / "big.bin", 100_000)
    before = analyze_storage(repo, ARTIFACTS).total_bytes
    os.link(original, repo / "same.bin")
    after = analyze_storage(repo, ARTIFACTS).total_bytes
    assert after == du(repo)
    assert after - before < original.stat().st_blocks * 512


def test_symlinks_are_not_followed(repo: Path, tmp_path: Path) -> None:
    write(tmp_path / "outside" / "huge.bin", 500_000)
    (repo / "loop").symlink_to(repo)
    (repo / "node_modules").symlink_to(tmp_path / "outside")
    (repo / "broken").symlink_to(repo / "nope")
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.total_bytes == du(repo) < 500_000
    assert usage.artifacts == {}


def test_symlinked_repo_path_is_measured(repo: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(repo)
    assert analyze_storage(link, ARTIFACTS) == analyze_storage(repo, ARTIFACTS)


def test_missing_path_is_empty(tmp_path: Path) -> None:
    assert analyze_storage(tmp_path / "nope", ARTIFACTS).total_bytes == 0


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_unreadable_dir_is_skipped(repo: Path) -> None:
    before = analyze_storage(repo, ARTIFACTS).total_bytes
    locked = write(repo / "locked" / "file").parent
    locked.chmod(0)
    try:
        after = analyze_storage(repo, ARTIFACTS).total_bytes
    finally:
        locked.chmod(0o755)
    assert before <= after < du(repo)


@pytest.mark.parametrize("name", ODD_NAMES, ids=ascii)
def test_odd_names(repo: Path, name: str) -> None:
    write(repo / name / "dist" / name)
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.total_bytes == du(repo)
    assert usage.artifacts == {"dist": du(repo / name / "dist")}


def test_self_referencing_and_dangling_symlinks(repo: Path) -> None:
    (repo / "self").symlink_to("self")
    (repo / "parent").symlink_to("..")
    (repo / "dist").symlink_to("missing")
    usage = analyze_storage(repo, ARTIFACTS)
    assert usage.total_bytes == du(repo)
    assert usage.artifacts == {}


def test_special_files_do_not_block(repo: Path) -> None:
    os.mkfifo(repo / "pipe")
    assert analyze_storage(repo, ARTIFACTS).total_bytes == du(repo)
