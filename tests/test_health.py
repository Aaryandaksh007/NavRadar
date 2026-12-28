"""Tests for the repository health check."""

from pathlib import Path

import pytest

from navradar.config import HealthConfig
from navradar.health import check_health


def touch(directory: Path, *names: str) -> None:
    for name in names:
        (directory / name).write_text("x")


@pytest.mark.parametrize(
    ("files", "score", "missing"),
    [
        ([], 0, ["README", "LICENSE", ".gitignore"]),
        (["README.md"], 33, ["LICENSE", ".gitignore"]),
        (["README.md", ".gitignore"], 67, ["LICENSE"]),
        (["README.md", "LICENSE", ".gitignore"], 100, []),
    ],
)
def test_scores(tmp_path: Path, files: list[str], score: int, missing: list[str]) -> None:
    touch(tmp_path, *files)
    health = check_health(tmp_path, HealthConfig())
    assert health.score == score
    assert health.missing_items == missing


@pytest.mark.parametrize("name", ["README", "readme.md", "ReadMe.RST"])
def test_readme_names(tmp_path: Path, name: str) -> None:
    touch(tmp_path, name)
    assert check_health(tmp_path, HealthConfig()).has_readme


@pytest.mark.parametrize(
    "name", ["LICENSE", "license.txt", "Licence.md", "LICENSE-MIT", "COPYING", "UNLICENSE"]
)
def test_license_names(tmp_path: Path, name: str) -> None:
    touch(tmp_path, name)
    assert check_health(tmp_path, HealthConfig()).has_license


def test_similar_names_and_directories_do_not_count(tmp_path: Path) -> None:
    touch(tmp_path, "readme_generator.py", "licenses.json", "x.gitignore")
    (tmp_path / "README").mkdir()
    (tmp_path / "LICENSE").symlink_to(tmp_path / "nope")
    assert check_health(tmp_path, HealthConfig()).score == 0


def test_only_required_items_are_scored(tmp_path: Path) -> None:
    touch(tmp_path, "README.md")
    health = check_health(tmp_path, HealthConfig(require_license=False))
    assert health.score == 50
    assert health.missing_items == [".gitignore"]
    assert not health.has_license


def test_nothing_required_is_healthy(tmp_path: Path) -> None:
    config = HealthConfig(require_readme=False, require_license=False, require_gitignore=False)
    assert check_health(tmp_path, config).score == 100


def test_missing_path_scores_zero(tmp_path: Path) -> None:
    assert check_health(tmp_path / "nope", HealthConfig()).score == 0
