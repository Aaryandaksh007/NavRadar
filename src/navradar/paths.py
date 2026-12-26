"""XDG base directory resolution for NavRadar's config and cache files."""

import os
from pathlib import Path

APP_NAME = "navradar"


def _xdg_base(env_var: str, fallback: str) -> Path:
    # The XDG spec says empty and relative values must be ignored.
    value = os.environ.get(env_var, "")
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / fallback


def get_config_dir() -> Path:
    return _xdg_base("XDG_CONFIG_HOME", ".config") / APP_NAME


def get_cache_dir() -> Path:
    return _xdg_base("XDG_CACHE_HOME", ".cache") / APP_NAME


def get_config_file(override: Path | None = None) -> Path:
    """Return ``override`` (with ``~`` expanded) or the default config file path."""
    if override is not None:
        return override.expanduser()
    return get_config_dir() / "config.toml"


def get_cache_db_path() -> Path:
    return get_cache_dir() / "cache.db"
