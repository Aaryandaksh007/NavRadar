"""Headless pilot tests for the Textual dashboard."""

import threading
import time
from pathlib import Path

import pytest
from conftest import GitRepoFactory

from navradar import scanner
from navradar.config import NavRadarConfig, ScanConfig
from navradar.models import RepoInfo
from navradar.tui.app import NavRadarApp
from navradar.tui.widgets.header_bar import HeaderBar

SIZE = (120, 30)


@pytest.fixture(autouse=True)
def cache_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))


@pytest.fixture
def root(git_repo_factory: GitRepoFactory) -> Path:
    clean = git_repo_factory("ws/clean", files={"README.md": "x"})
    dirty = git_repo_factory("ws/dirty")
    (dirty / "new.txt").write_text("x")
    return clean.parent


def header_text(app: NavRadarApp) -> str:
    return str(app.query_one(HeaderBar).render())


async def test_header_shows_the_scan_totals(root: Path) -> None:
    app = NavRadarApp([root], NavRadarConfig())
    async with app.run_test(size=SIZE) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        text = header_text(app)
    assert "NAVRADAR" in text
    assert "2 repos" in text
    assert "1 dirty" in text
    assert "Health: 16%" in text
    assert "Scanned just now" in text


async def test_header_tells_cached_results_apart(root: Path) -> None:
    for expected in ("Scanned", "Cached"):
        app = NavRadarApp([root], NavRadarConfig())
        async with app.run_test(size=SIZE) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert f"{expected} just now" in header_text(app)


async def test_header_shows_progress() -> None:
    app = NavRadarApp([], NavRadarConfig())
    async with app.run_test(size=SIZE) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.query_one(HeaderBar).show_progress(3, 9)
        assert "Scanning 3/9 repos" in header_text(app)


async def test_empty_workspace(tmp_path: Path) -> None:
    app = NavRadarApp([tmp_path], NavRadarConfig())
    async with app.run_test(size=SIZE) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert "0 repos" in header_text(app)
        assert "Health: -" in header_text(app)


@pytest.mark.parametrize("key", ["q", "ctrl+c"])
async def test_quit_keys(root: Path, key: str) -> None:
    app = NavRadarApp([root], NavRadarConfig())
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press(key)
        await pilot.pause()
        assert not app.is_running


async def test_quitting_abandons_a_running_scan(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    inspected: list[Path] = []
    real = scanner._inspect_repo

    def slow_inspect(path: Path, config: NavRadarConfig) -> tuple[RepoInfo, int]:
        inspected.append(path)
        started.set()
        time.sleep(0.05)
        return real(path, config)

    monkeypatch.setattr(scanner, "discover_repos", lambda *a, **k: [root / "clean"] * 500)
    monkeypatch.setattr(scanner, "_inspect_repo", slow_inspect)
    app = NavRadarApp([root], NavRadarConfig(scan=ScanConfig(workers=1)))
    async with app.run_test(size=SIZE) as pilot:
        while not started.is_set():
            await pilot.pause(0.01)
        await pilot.press("q")
    assert len(inspected) < 100
