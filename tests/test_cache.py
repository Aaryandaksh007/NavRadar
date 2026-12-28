"""Tests for the SQLite scan cache."""

import os
import sqlite3
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import GitRepoFactory

from navradar.cache import ScanCache, get_git_mtime
from navradar.models import DiskUsage, GitStatus, HealthCheck, RepoInfo, RepoState

TTL = 300


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "cache" / "navradar" / "cache.db"


@pytest.fixture
def cache(db_path: Path) -> Iterator[ScanCache]:
    with ScanCache(db_path) as instance:
        yield instance


@pytest.fixture
def repo(git_repo_factory: GitRepoFactory) -> Path:
    return git_repo_factory(files={"a.txt": "a"})


def make_info(path: Path, age: float = 0) -> RepoInfo:
    return RepoInfo(
        name=path.name,
        path=path,
        git=GitStatus(state=RepoState.CLEAN, branch="main", commit_message="añadir ✓"),
        disk=DiskUsage(total_bytes=10, git_dir_bytes=5, artifacts={"dist": 1}),
        health=HealthCheck(has_readme=True, has_license=True, has_gitignore=True, score=100),
        scanned_at=datetime.now(UTC) - timedelta(seconds=age),
    )


def test_hit_returns_the_same_data(cache: ScanCache, repo: Path) -> None:
    info = make_info(repo)
    cache.set(info, get_git_mtime(repo))
    cached = cache.get(repo, TTL)
    assert cached is not None
    assert cached.from_cache
    assert cached.model_copy(update={"from_cache": False}) == info


def test_unknown_repo_is_a_miss(cache: ScanCache, repo: Path) -> None:
    assert cache.get(repo, TTL) is None


def test_ttl_expiry(cache: ScanCache, repo: Path) -> None:
    cache.set(make_info(repo, age=100), get_git_mtime(repo))
    assert cache.get(repo, 200) is not None
    assert cache.get(repo, 50) is None
    assert cache.get(repo, 0) is None


def test_entry_from_the_future_is_a_miss(cache: ScanCache, repo: Path) -> None:
    cache.set(make_info(repo, age=-1000), get_git_mtime(repo))
    assert cache.get(repo, TTL) is None


@pytest.mark.parametrize("name", ["index", "HEAD"])
def test_git_mtime_change_invalidates(cache: ScanCache, repo: Path, name: str) -> None:
    mtime = get_git_mtime(repo)
    cache.set(make_info(repo), mtime)
    os.utime(repo / ".git" / name, ns=(mtime + 1_000_000, mtime + 1_000_000))
    assert cache.get(repo, TTL) is None


def test_git_mtime_follows_a_worktree_git_file(repo: Path) -> None:
    worktree = repo.parent / "worktree"
    subprocess.run(
        ["git", "worktree", "add", str(worktree)], cwd=repo, check=True, capture_output=True
    )
    head = repo / ".git" / "worktrees" / "worktree" / "HEAD"
    os.utime(head, ns=(2**61, 2**61))
    assert get_git_mtime(worktree) == head.stat().st_mtime_ns


def test_git_mtime_without_a_repo_is_zero(tmp_path: Path) -> None:
    assert get_git_mtime(tmp_path) == 0


def test_set_replaces_the_previous_entry(cache: ScanCache, repo: Path) -> None:
    mtime = get_git_mtime(repo)
    cache.set(make_info(repo, age=100), mtime)
    newer = make_info(repo)
    cache.set(newer, mtime)
    cached = cache.get(repo, TTL)
    assert cached is not None
    assert cached.scanned_at == newer.scanned_at
    assert cache.get_stats().repo_count == 1


def test_persists_in_wal_mode(db_path: Path, repo: Path) -> None:
    with ScanCache(db_path) as cache:
        cache.set(make_info(repo), get_git_mtime(repo))
    connection = sqlite3.connect(db_path)
    assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    connection.close()
    with ScanCache(db_path) as cache:
        assert cache.get(repo, TTL) is not None


def test_stats_and_clear(cache: ScanCache, db_path: Path, repo: Path) -> None:
    empty = cache.get_stats()
    assert (empty.repo_count, empty.last_scan_at) == (0, None)

    latest = make_info(repo)
    cache.set(latest, 0)
    cache.set(make_info(repo / "other", age=50), 0)
    stats = cache.get_stats()
    assert stats.db_path == db_path
    assert stats.repo_count == 2
    assert stats.size_bytes > 0
    assert stats.last_scan_at is not None
    assert abs(stats.last_scan_at - latest.scanned_at) < timedelta(milliseconds=1)

    assert cache.clear() == 2
    assert cache.get_stats().repo_count == 0


def test_corrupt_database_is_replaced(db_path: Path, repo: Path) -> None:
    db_path.parent.mkdir(parents=True)
    db_path.write_bytes(b"not a database" * 100)
    with ScanCache(db_path) as cache:
        cache.set(make_info(repo), get_git_mtime(repo))
        assert cache.get(repo, TTL) is not None


def test_other_schema_version_is_discarded(db_path: Path, repo: Path) -> None:
    with ScanCache(db_path) as cache:
        cache.set(make_info(repo), get_git_mtime(repo))
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA user_version = 999")
    connection.close()
    with ScanCache(db_path) as cache:
        assert cache.get_stats().repo_count == 0


def test_non_utf8_path_is_not_cached(cache: ScanCache, tmp_path: Path) -> None:
    path = tmp_path / os.fsdecode(b"caf\xe9")
    cache.set(make_info(path), 0)
    assert cache.get(path, TTL) is None


def test_use_from_many_threads(cache: ScanCache, tmp_path: Path) -> None:
    paths = [tmp_path / str(number) for number in range(50)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda path: cache.set(make_info(path), 0), paths))
        results = list(pool.map(lambda path: cache.get(path, TTL), paths))
    assert [result.path for result in results if result] == paths
