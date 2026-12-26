"""Disk usage of a repository, broken down by ``.git`` and build artifacts."""

import os
from pathlib import Path

from navradar.models import DiskUsage

# POSIX reports st_blocks in 512-byte units, whatever the filesystem block size.
_BLOCK_SIZE = 512


def analyze_storage(repo_path: Path, tracked_artifacts: set[str]) -> DiskUsage:
    """Measure the allocated size of ``repo_path``, like ``du``.

    ``git_dir_bytes`` covers the top-level ``.git``. ``artifacts`` sums the
    directories with a tracked name at any depth, listing only names that were
    found. An artifact nested in another counts towards the outer one, so no
    byte is reported twice. Symlinks are never followed, hardlinked files count
    once, and unreadable entries are skipped.
    """
    root = os.path.realpath(repo_path)
    try:
        info = os.stat(root)
    except OSError:
        return DiskUsage(total_bytes=0, git_dir_bytes=0)

    total = info.st_blocks * _BLOCK_SIZE
    git_dir = 0
    artifacts: dict[str, int] = {}
    seen = {(info.st_dev, info.st_ino)}
    # Each directory carries the artifact it belongs to and whether it is in .git.
    stack: list[tuple[str, str | None, bool]] = [(root, None, False)]
    while stack:
        directory, artifact, in_git = stack.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            continue

        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            # Directories are tracked as well, in case a bind mount forms a loop.
            if is_dir or info.st_nlink > 1:
                identity = (info.st_dev, info.st_ino)
                if identity in seen:
                    continue
                seen.add(identity)

            entry_in_git = in_git or (directory == root and entry.name == ".git")
            entry_artifact = artifact
            # Names inside .git are not artifacts: a "build" branch prefix
            # creates .git/refs/heads/build.
            if is_dir and artifact is None and not entry_in_git and entry.name in tracked_artifacts:
                entry_artifact = entry.name

            size = info.st_blocks * _BLOCK_SIZE
            total += size
            if entry_in_git:
                git_dir += size
            elif entry_artifact is not None:
                artifacts[entry_artifact] = artifacts.get(entry_artifact, 0) + size
            if is_dir:
                stack.append((entry.path, entry_artifact, entry_in_git))

    return DiskUsage(
        total_bytes=total, git_dir_bytes=git_dir, artifacts=dict(sorted(artifacts.items()))
    )
