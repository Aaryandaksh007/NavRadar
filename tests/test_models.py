"""Tests for the core Pydantic models."""

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import GitRepoFactory
from pydantic import ValidationError

from navradar.models import (
    DiskUsage,
    GitStatus,
    HealthCheck,
    RepoInfo,
    RepoState,
    ScanSummary,
)

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def make_health(score: int = 100) -> HealthCheck:
    return HealthCheck(has_readme=True, has_license=True, has_gitignore=True, score=score)


def make_repo() -> RepoInfo:
    return RepoInfo(
        name="demo",
        path=Path("/tmp/demo"),
        git=GitStatus(state=RepoState.DIRTY, branch="main", modified_count=2, last_commit_at=NOW),
        disk=DiskUsage(total_bytes=300, git_dir_bytes=100, artifacts={"node_modules": 50}),
        health=make_health(),
        scanned_at=NOW,
    )


def test_clean_status_is_not_dirty() -> None:
    assert not GitStatus(state=RepoState.CLEAN).is_dirty


@pytest.mark.parametrize("field", ["staged_count", "modified_count", "untracked_count"])
def test_any_change_count_makes_status_dirty(field: str) -> None:
    status = GitStatus.model_validate({"state": "dirty", field: 1})
    assert status.is_dirty


def test_ahead_and_behind_do_not_make_status_dirty() -> None:
    assert not GitStatus(state=RepoState.CLEAN, ahead=3, behind=2).is_dirty


def test_artifact_total_bytes() -> None:
    disk = DiskUsage(total_bytes=100, git_dir_bytes=10, artifacts={"a": 20, "b": 30})
    assert disk.artifact_total_bytes == 50
    assert DiskUsage(total_bytes=0, git_dir_bytes=0).artifact_total_bytes == 0


@pytest.mark.parametrize("field", ["total_bytes", "git_dir_bytes"])
def test_disk_usage_rejects_negative_sizes(field: str) -> None:
    with pytest.raises(ValidationError):
        DiskUsage.model_validate({"total_bytes": 0, "git_dir_bytes": 0, field: -1})


@pytest.mark.parametrize("score", [0, 100])
def test_health_score_accepts_bounds(score: int) -> None:
    assert make_health(score).score == score


@pytest.mark.parametrize("score", [-1, 101])
def test_health_score_rejects_out_of_bounds(score: int) -> None:
    with pytest.raises(ValidationError):
        make_health(score)


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (GitStatus(state=RepoState.CLEAN), "branch"),
        (DiskUsage(total_bytes=1, git_dir_bytes=0), "total_bytes"),
        (make_health(), "score"),
        (make_repo(), "name"),
    ],
)
def test_models_are_frozen(
    model: GitStatus | DiskUsage | HealthCheck | RepoInfo, field: str
) -> None:
    with pytest.raises(ValidationError):
        setattr(model, field, None)


def test_scan_summary_json_round_trip() -> None:
    summary = ScanSummary(
        roots=[Path("/tmp")],
        repos=[make_repo()],
        total_repos=1,
        dirty_repos=1,
        unhealthy_repos=0,
        total_bytes=300,
        average_health=100.0,
        duration_ms=5,
        scanned_at=NOW,
    )
    restored = ScanSummary.model_validate_json(summary.model_dump_json())
    assert restored == summary
    with pytest.raises(ValidationError):
        restored.total_repos = 2


def test_git_repo_factory_creates_committed_repo(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory(files={"src/app.py": "print('hi')\n"})
    result = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, check=True, capture_output=True, text=True
    )
    assert result.stdout == ""
    assert (repo / ".git").is_dir()


def test_git_repo_factory_creates_bare_repo(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory("remote.git", bare=True, commit=False)
    assert (repo / "HEAD").is_file()
    assert not (repo / ".git").exists()
