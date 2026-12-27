"""Headless pilot tests for the Textual dashboard."""

import re
import threading
import time
from pathlib import Path

import pytest
from conftest import GitRepoFactory
from textual.pilot import Pilot
from textual.widgets import Static

from navradar import scanner
from navradar.cli import SortField
from navradar.config import NavRadarConfig, ScanConfig, StorageConfig, UIConfig
from navradar.models import RepoInfo
from navradar.tui.app import NavRadarApp
from navradar.tui.widgets.filter_bar import FilterBar, FilterMode, SearchInput
from navradar.tui.widgets.header_bar import HeaderBar
from navradar.tui.widgets.repo_table import RepoTable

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


@pytest.fixture
def workspace(git_repo_factory: GitRepoFactory) -> Path:
    """Four repos: alpha (dirty), beta (heavy), delta (healthy, on a branch), gamma."""
    alpha = git_repo_factory("ws/alpha", files={"README.md": "x"})
    (alpha / "new.txt").write_text("x")
    git_repo_factory("ws/beta", files={"big.bin": "x" * 3_000_000})
    delta = git_repo_factory(
        "ws/delta", files={"README.md": "x", "LICENSE": "x", ".gitignore": "x"}
    )
    (delta / ".git" / "HEAD").write_text("ref: refs/heads/feature/login\n")
    (delta / ".git" / "refs" / "heads" / "feature").mkdir()
    (delta / ".git" / "refs" / "heads" / "feature" / "login").write_text(
        (delta / ".git" / "refs" / "heads" / "main").read_text()
    )
    git_repo_factory("ws/gamma", files={"README.md": "x"})
    return alpha.parent


def table_app(workspace: Path, ui: UIConfig | None = None) -> NavRadarApp:
    config = NavRadarConfig(storage=StorageConfig(heavy_threshold_mb=1), ui=ui or UIConfig())
    return NavRadarApp([workspace], config)


async def ready(app: NavRadarApp, pilot: Pilot[None]) -> RepoTable:
    await app.workers.wait_for_complete()
    await pilot.pause()
    return app.query_one(RepoTable)


def names(table: RepoTable) -> list[str]:
    return [str(table.get_row_at(row)[1]) for row in range(table.row_count)]


def selected(table: RepoTable) -> str | None:
    return table.selected_repo.name if table.selected_repo else None


async def test_table_columns_and_cells(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        assert len(table.columns) == 7
        assert names(table) == ["alpha", "beta", "delta", "gamma"]
        health, _, branch, status, tracking, size, age = (str(c) for c in table.get_row_at(0))
        assert (health, branch, status, tracking) == ("●", "main", "DIRTY*", "·")
        assert re.fullmatch(r"[\d.]+ KB", size)
        assert age == "just now"
        assert str(table.get_row_at(2)[2]) == "feature/login"


async def test_columns_fill_the_width_after_a_resize(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        await pilot.press("j")
        for width in (100, 150):
            await pilot.resize_terminal(width, 30)
            await pilot.pause()
            total = sum(column.get_render_width(table) for column in table.columns.values())
            assert total == table.scrollable_content_region.width
            assert selected(table) == "beta"


async def test_vim_navigation(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        for key, expected in [
            ("j", "beta"),
            ("down", "delta"),
            ("k", "beta"),
            ("up", "alpha"),
            ("k", "alpha"),
            ("G", "gamma"),
            ("j", "gamma"),
            ("g", "alpha"),
            ("end", "gamma"),
            ("home", "alpha"),
        ]:
            await pilot.press(key)
            assert selected(table) == expected, key


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("ALPHA", ["alpha"]),
        ("login", ["delta"]),
        ("ws/ga", ["gamma"]),
        ("nothing", []),
    ],
    # pytest puts the default ids in tmp_path, where the search would find them.
    ids=["name", "branch", "path", "none"],
)
async def test_live_search(workspace: Path, query: str, expected: list[str]) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        await pilot.press("slash", *query)
        await pilot.pause()
        assert app.query_one(SearchInput).value == query
        assert names(table) == expected


async def test_escape_leaves_the_search_and_keeps_its_text(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        # Every one of these letters is also a shortcut.
        await pilot.press("slash", *"sfjdq")
        await pilot.pause()
        assert app.is_running
        assert app.query_one(FilterBar).mode is FilterMode.ALL
        await pilot.press("escape")
        await pilot.pause()
        assert app.focused is table
        assert app.query_one(SearchInput).value == "sfjdq"


async def test_filter_cycling_and_shortcuts(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        everything = ["alpha", "beta", "delta", "gamma"]
        for key, expected in [
            ("f", ["alpha"]),
            ("f", ["alpha", "beta", "gamma"]),
            ("f", ["beta"]),
            ("f", everything),
            ("d", ["alpha"]),
            ("u", ["alpha", "beta", "gamma"]),
            ("h", ["beta"]),
            ("a", everything),
        ]:
            await pilot.press(key)
            await pilot.pause()
            assert names(table) == expected, key


async def test_sort_cycling_and_direction(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        await pilot.press("S")
        assert names(table) == ["gamma", "delta", "beta", "alpha"]
        assert "name ▼" in str(table.border_subtitle)
        await pilot.press("s")
        assert names(table)[0] == "beta"
        assert "size ▼" in str(table.border_subtitle)
        for _ in range(len(SortField) - 1):
            await pilot.press("s")
        assert "name ▼" in str(table.border_subtitle)


async def test_sort_defaults_come_from_the_config(workspace: Path) -> None:
    app = table_app(workspace, UIConfig(default_sort="size", sort_descending=True))
    async with app.run_test(size=SIZE) as pilot:
        assert names(await ready(app, pilot))[0] == "beta"


async def test_selection_follows_the_repository(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        await pilot.press("j", "S")
        assert selected(table) == "beta"
        await pilot.press("h")
        await pilot.pause()
        assert selected(table) == "beta"


async def test_empty_filter_result_is_stable(workspace: Path) -> None:
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        table = await ready(app, pilot)
        message = app.query_one("#message")
        assert not message.display
        await pilot.press("slash", *"zzz", "escape")
        await pilot.press("j", "k", "g", "G", "s", "S", "f", "enter")
        await pilot.pause()
        assert table.row_count == 0
        assert selected(table) is None
        assert message.display

        await pilot.press("a", "slash", *["backspace"] * 3)
        await pilot.pause()
        assert table.row_count == 4
        assert not message.display


async def test_filters_fit_the_minimum_width(workspace: Path) -> None:
    app = NavRadarApp([workspace], NavRadarConfig())
    async with app.run_test(size=(100, 28)) as pilot:
        await ready(app, pilot)
        modes = app.query_one("#filter-modes", Static)
        text = str(modes.render())
        assert text.endswith("[Heavy >500MB] (h)")
        assert len(text) <= modes.size.width


async def test_keys_before_the_scan_finishes(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    real = scanner.discover_repos

    def slow_discover(*args: object, **kwargs: object) -> list[Path]:
        release.wait(5)
        return real([workspace])

    monkeypatch.setattr(scanner, "discover_repos", slow_discover)
    app = table_app(workspace)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("j", "G", "f", "S")
        release.set()
        assert names(await ready(app, pilot)) == ["alpha"]
