"""SQLite cache of per-repository scan results."""

import os
import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from pydantic import BaseModel, ConfigDict, ValidationError

from navradar.models import RepoInfo

# Bump when the table or the RepoInfo model changes; older caches are discarded.
_SCHEMA_VERSION = 1


class CacheStats(BaseModel):
    model_config = ConfigDict(frozen=True)

    db_path: Path
    size_bytes: int
    repo_count: int
    last_scan_at: datetime | None = None


def get_git_mtime(repo_path: Path) -> int:
    """Return the newest mtime (ns) of the repository's index and HEAD, or 0."""
    git_dir = _resolve_git_dir(repo_path)
    newest = 0
    for name in ("index", "HEAD"):
        try:
            newest = max(newest, (git_dir / name).stat().st_mtime_ns)
        except OSError:
            continue
    return newest


def _resolve_git_dir(repo_path: Path) -> Path:
    git_path = repo_path / ".git"
    try:
        # Worktrees and submodules have a ".git" file pointing to the real one.
        if git_path.is_file():
            content = os.fsdecode(git_path.read_bytes())
            return repo_path / content.removeprefix("gitdir:").strip()
    except OSError:
        pass
    return git_path


class ScanCache:
    """Scan results keyed by repository path. Safe to share between threads."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self._connection = self._open()
        except sqlite3.DatabaseError as exc:
            if exc.sqlite_errorcode not in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                raise
            # The cache can always be rebuilt, so a damaged one is replaced.
            for suffix in ("", "-wal", "-shm"):
                Path(f"{db_path}{suffix}").unlink(missing_ok=True)
            self._connection = self._open()

    def _open(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path, isolation_level=None, check_same_thread=False)
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            if connection.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION:
                connection.execute("DROP TABLE IF EXISTS repos")
                connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS repos ("
                "path TEXT PRIMARY KEY, git_mtime INTEGER NOT NULL, "
                "scanned_at REAL NOT NULL, data TEXT NOT NULL)"
            )
        except BaseException:
            connection.close()
            raise
        return connection

    def get(self, repo_path: Path, ttl_seconds: int) -> RepoInfo | None:
        """Return the cached result, or None if absent, expired or outdated."""
        try:
            with self._lock:
                row = self._connection.execute(
                    "SELECT git_mtime, scanned_at, data FROM repos WHERE path = ?",
                    (str(repo_path),),
                ).fetchone()
        except UnicodeEncodeError:  # see set()
            return None
        if row is None:
            return None
        git_mtime, scanned_at, data = row
        # A negative age means the clock was moved back, so it cannot be trusted.
        if not 0 <= time.time() - scanned_at < ttl_seconds:
            return None
        if git_mtime != get_git_mtime(repo_path):
            return None
        try:
            return RepoInfo.model_validate_json(data).model_copy(update={"from_cache": True})
        except ValidationError:
            return None

    def set(self, repo: RepoInfo, git_mtime: int) -> None:
        """Store a scan result.

        Take ``git_mtime`` from ``get_git_mtime()`` *before* inspecting the
        repository. A change made during the scan then invalidates the entry.
        """
        try:
            row = (
                str(repo.path),
                git_mtime,
                repo.scanned_at.timestamp(),
                repo.model_dump_json(),
            )
            with self._lock:
                self._connection.execute("INSERT OR REPLACE INTO repos VALUES (?, ?, ?, ?)", row)
        except ValueError:
            # Paths that are not valid UTF-8 cannot be stored as text: skip them.
            return

    def get_stats(self) -> CacheStats:
        with self._lock:
            count, last_scan = self._connection.execute(
                "SELECT COUNT(*), MAX(scanned_at) FROM repos"
            ).fetchone()
        size = 0
        # Recent writes live in the write-ahead log until they are checkpointed.
        for suffix in ("", "-wal"):
            try:
                size += os.stat(f"{self._db_path}{suffix}").st_size
            except OSError:
                continue
        return CacheStats(
            db_path=self._db_path,
            size_bytes=size,
            repo_count=count,
            last_scan_at=None if last_scan is None else datetime.fromtimestamp(last_scan, UTC),
        )

    def clear(self) -> int:
        """Remove every entry, compact the database and return the number removed."""
        with self._lock:
            removed = self._connection.execute("DELETE FROM repos").rowcount
            self._connection.execute("VACUUM")
            self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return removed

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
