"""Find Git repositories below a set of root directories."""

import os
from collections import deque
from pathlib import Path

# Kernel and runtime filesystems that are never descended into.
_VIRTUAL_DIRS = tuple(Path(p) for p in ("/proc", "/sys", "/dev", "/run"))


def discover_repos(
    roots: list[Path],
    max_depth: int = 4,
    ignore_dirs: set[str] | None = None,
    follow_symlinks: bool = False,
) -> list[Path]:
    """Return the sorted, unique paths of the repositories under ``roots``.

    A root is at depth 0. A directory containing a ``.git`` directory or file is
    a repository, and nothing below it is searched. Unreadable and missing
    directories are skipped.

    Roots are always resolved, even if they are symlinks, and a root *below* a
    virtual directory (such as a drive under ``/run/media``) is searched.
    """
    ignored = ignore_dirs or set()
    # Breadth-first across all roots at once, so that a directory reachable from
    # several roots is first visited at its shallowest depth.
    queue: deque[tuple[Path, int]] = deque()
    for root in roots:
        resolved = Path(os.path.realpath(root.expanduser()))
        if resolved not in _VIRTUAL_DIRS:
            queue.append((resolved, 0))

    seen: set[tuple[int, int]] = set()
    repos: list[Path] = []
    while queue:
        directory, depth = queue.popleft()
        try:
            info = directory.stat()
            identity = (info.st_dev, info.st_ino)
            if identity in seen:
                continue
            seen.add(identity)
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            continue

        if any(_is_git_marker(entry) for entry in entries):
            repos.append(directory)
            continue
        if depth >= max_depth:
            continue
        for entry in entries:
            if entry.name in ignored:
                continue
            child = _subdirectory(entry, follow_symlinks)
            if child is not None:
                queue.append((child, depth + 1))

    return sorted(repos)


def _is_git_marker(entry: os.DirEntry[str]) -> bool:
    # ".git" is a file in worktrees and submodules.
    if entry.name != ".git":
        return False
    try:
        return entry.is_dir() or entry.is_file()
    except OSError:
        return False


def _subdirectory(entry: os.DirEntry[str], follow_symlinks: bool) -> Path | None:
    """Return the directory to search for ``entry``, or None to skip it."""
    try:
        if not entry.is_dir(follow_symlinks=follow_symlinks):
            return None
        if entry.is_symlink():
            # Report the target, so results do not depend on traversal order.
            target = Path(os.path.realpath(entry.path))
            if any(target.is_relative_to(virtual) for virtual in _VIRTUAL_DIRS):
                return None
            return target
    except OSError:
        return None
    path = Path(entry.path)
    return None if path in _VIRTUAL_DIRS else path
