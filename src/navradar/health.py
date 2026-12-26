"""Baseline repository hygiene check."""

import os
import re
from pathlib import Path

from navradar.config import HealthConfig
from navradar.models import HealthCheck

_README = re.compile(r"readme(\..+)?", re.IGNORECASE)
# Covers names such as LICENSE.md, LICENSE-MIT and the GNU convention COPYING.
_LICENSE = re.compile(r"(licen[sc]e|copying|unlicense)([.-].+)?", re.IGNORECASE)
_GITIGNORE = re.compile(r"\.gitignore", re.IGNORECASE)


def check_health(repo_path: Path, config: HealthConfig) -> HealthCheck:
    """Look for a README, a license and a ``.gitignore`` at the top level.

    The score is the percentage of *required* items present, and only required
    items are listed as missing. With nothing required the score is 100.
    """
    names = _top_level_files(repo_path)
    has_readme = any(_README.fullmatch(name) for name in names)
    has_license = any(_LICENSE.fullmatch(name) for name in names)
    has_gitignore = any(_GITIGNORE.fullmatch(name) for name in names)

    required = [
        (label, present)
        for label, present, is_required in (
            ("README", has_readme, config.require_readme),
            ("LICENSE", has_license, config.require_license),
            (".gitignore", has_gitignore, config.require_gitignore),
        )
        if is_required
    ]
    missing = [label for label, present in required if not present]
    score = round(100 * (len(required) - len(missing)) / len(required)) if required else 100
    return HealthCheck(
        has_readme=has_readme,
        has_license=has_license,
        has_gitignore=has_gitignore,
        missing_items=missing,
        score=score,
    )


def _top_level_files(repo_path: Path) -> list[str]:
    try:
        with os.scandir(repo_path) as entries:
            return [entry.name for entry in entries if _is_file(entry)]
    except OSError:
        return []


def _is_file(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_file()
    except OSError:
        return False
