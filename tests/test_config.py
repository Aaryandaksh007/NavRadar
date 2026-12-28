"""Tests for XDG path resolution and the TOML config loader."""

from pathlib import Path

import pytest

from navradar.config import (
    ConfigError,
    NavRadarConfig,
    ScanConfig,
    StorageConfig,
    UIConfig,
    load_config,
    render_config,
    render_default_config,
)
from navradar.paths import get_cache_db_path, get_cache_dir, get_config_dir, get_config_file


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point HOME at a temp dir so the user's real config is never read."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    return tmp_path


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_default_paths(home: Path) -> None:
    assert get_config_dir() == home / ".config" / "navradar"
    assert get_config_file() == home / ".config" / "navradar" / "config.toml"
    assert get_cache_dir() == home / ".cache" / "navradar"
    assert get_cache_db_path() == home / ".cache" / "navradar" / "cache.db"


def test_xdg_env_overrides(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "cfg"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "cch"))
    assert get_config_file() == home / "cfg" / "navradar" / "config.toml"
    assert get_cache_db_path() == home / "cch" / "navradar" / "cache.db"


@pytest.mark.parametrize("value", ["", "relative/dir"])
def test_invalid_xdg_values_are_ignored(
    value: str, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", value)
    assert get_config_dir() == home / ".config" / "navradar"


def test_config_file_override_expands_tilde(home: Path) -> None:
    assert get_config_file(Path("~/custom.toml")) == home / "custom.toml"


def test_missing_default_file_gives_defaults() -> None:
    config = load_config()
    assert config == NavRadarConfig()
    assert config.scan.roots == [Path(".")]
    assert config.scan.max_depth == 4
    assert config.storage.heavy_threshold_mb == 500
    assert config.cache.ttl_seconds == 300


def test_missing_explicit_file_is_an_error(home: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(home / "nope.toml")


def test_loads_default_location(home: Path) -> None:
    write(get_config_file(), "[scan]\nmax_depth = 2\n")
    assert load_config().scan.max_depth == 2


def test_partial_config_keeps_other_defaults(home: Path) -> None:
    path = write(home / "c.toml", '[scan]\nworkers = 2\n[ui]\ndefault_sort = "size"\n')
    config = load_config(path)
    assert config.scan.workers == 2
    assert config.scan.max_depth == 4
    assert config.ui.default_sort == "size"
    assert config.health.require_license


def test_roots_expand_tilde(home: Path) -> None:
    path = write(home / "c.toml", '[scan]\nroots = ["~/dev", "/srv/git"]\n')
    assert load_config(path).scan.roots == [home / "dev", Path("/srv/git")]


def test_empty_roots_fall_back_to_current_dir(home: Path) -> None:
    path = write(home / "c.toml", "[scan]\nroots = []\n")
    assert load_config(path).scan.roots == [Path(".")]


@pytest.mark.parametrize(
    "content",
    [
        "[scan\n",
        "[scan]\nmax_depth = -1\n",
        "[scan]\nworkers = 0\n",
        '[scan]\nroots = ["~no-such-user-navradar/x"]\n',
        '[ui]\ndefault_sort = "colour"\n',
        "[scan]\nmax_dept = 3\n",
        "[unknown]\n",
    ],
)
def test_invalid_config_raises(content: str, home: Path) -> None:
    path = write(home / "c.toml", content)
    with pytest.raises(ConfigError, match="c.toml"):
        load_config(path)


def test_non_utf8_file_raises(home: Path) -> None:
    path = home / "c.toml"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError):
        load_config(path)


def test_directory_as_config_raises(home: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(home)


def test_default_config_round_trip(home: Path) -> None:
    config = load_config(write(home / "c.toml", render_default_config()))
    assert config.scan.roots == [home / "projects", home / "code"]
    defaults = NavRadarConfig()
    scan = config.scan.model_copy(update={"roots": defaults.scan.roots})
    assert config.model_copy(update={"scan": scan}) == defaults


def test_render_config_round_trip(home: Path) -> None:
    config = NavRadarConfig(
        scan=ScanConfig(
            roots=[Path('/a "quoted" \\ path'), Path("/ünï\tcode\x7f")],
            ignore_dirs=set(),
            follow_symlinks=True,
        ),
        storage=StorageConfig(tracked_artifacts={"b", "a"}),
        ui=UIConfig(default_sort="size"),
    )
    assert load_config(write(home / "c.toml", render_config(config))) == config
    assert 'tracked_artifacts = ["a", "b"]' in render_config(config)
    defaults = NavRadarConfig()
    assert load_config(write(home / "d.toml", render_config(defaults))) == defaults
