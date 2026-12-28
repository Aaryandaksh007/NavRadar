"""TOML configuration loading and validation."""

import json
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from navradar.paths import get_config_file


class ConfigError(Exception):
    """The configuration file cannot be read, parsed or validated."""


class _Section(BaseModel):
    # Unknown keys are rejected so that typos do not silently do nothing.
    model_config = ConfigDict(frozen=True, extra="forbid")


class ScanConfig(_Section):
    roots: list[Path] = Field(default_factory=lambda: [Path(".")])
    max_depth: int = Field(default=4, ge=0)
    ignore_dirs: set[str] = Field(
        default_factory=lambda: {".cache", ".local", ".Trash", "__pycache__"}
    )
    workers: int = Field(default=8, ge=1)
    follow_symlinks: bool = False

    @field_validator("roots")
    @classmethod
    def _expand_roots(cls, roots: list[Path]) -> list[Path]:
        try:
            expanded = [root.expanduser() for root in roots]
        except RuntimeError as exc:  # e.g. "~nosuchuser"
            raise ValueError(str(exc)) from exc
        return expanded or [Path(".")]


class StorageConfig(_Section):
    heavy_threshold_mb: int = Field(default=500, ge=0)
    tracked_artifacts: set[str] = Field(
        default_factory=lambda: {
            "node_modules",
            ".venv",
            "venv",
            "target",
            "dist",
            "build",
            ".next",
            ".tox",
        }
    )


class HealthConfig(_Section):
    require_readme: bool = True
    require_license: bool = True
    require_gitignore: bool = True


class CacheConfig(_Section):
    enabled: bool = True
    ttl_seconds: int = Field(default=300, ge=0)


class UIConfig(_Section):
    default_sort: Literal["name", "size", "modified", "health", "status"] = "name"
    sort_descending: bool = False
    show_detail_panel: bool = True


class NavRadarConfig(_Section):
    scan: ScanConfig = Field(default_factory=ScanConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    health: HealthConfig = Field(default_factory=HealthConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    ui: UIConfig = Field(default_factory=UIConfig)


_DEFAULT_CONFIG = """\
# NavRadar configuration

[scan]
# Directories searched for Git repositories.
roots = ["~/projects", "~/code"]
# How many directory levels below each root to search.
max_depth = 4
# Directory names that are never searched.
ignore_dirs = [".cache", ".local", ".Trash", "__pycache__"]
# Number of repositories inspected in parallel.
workers = 8
follow_symlinks = false

[storage]
# Repositories larger than this (in MB) count as heavy.
heavy_threshold_mb = 500
# Directory names reported separately in the disk breakdown.
tracked_artifacts = ["node_modules", ".venv", "venv", "target", "dist", "build", ".next", ".tox"]

[health]
require_readme = true
require_license = true
require_gitignore = true

[cache]
enabled = true
# Seconds before a cached result is rescanned.
ttl_seconds = 300

[ui]
# One of: name, size, modified, health, status.
default_sort = "name"
sort_descending = false
show_detail_panel = true
"""


def render_default_config() -> str:
    """Return the documented default ``config.toml``."""
    return _DEFAULT_CONFIG


def render_config(config: NavRadarConfig) -> str:
    """Return ``config`` as TOML that loads back to an equal configuration."""
    sections = []
    for section, values in config:
        lines = [f"[{section}]", *(f"{key} = {_toml_value(value)}" for key, value in values)]
        sections.append("\n".join(lines) + "\n")
    return "\n".join(sections)


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, set):
        value = sorted(value)
    if isinstance(value, list):
        return f"[{', '.join(_toml_value(item) for item in value)}]"
    # JSON strings are valid TOML, except that TOML also requires DEL to be escaped.
    return json.dumps(str(value), ensure_ascii=False).replace("\x7f", "\\u007f")


def load_config(config_path: Path | None = None) -> NavRadarConfig:
    """Load the config file, filling unset values with defaults.

    A missing default file yields the defaults. A missing ``config_path`` that
    was asked for explicitly is an error.
    """
    path = get_config_file(config_path)
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
        return NavRadarConfig.model_validate(data)
    except FileNotFoundError as exc:
        if config_path is None:
            return NavRadarConfig()
        raise ConfigError(f"config file not found: {path}") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc
    except ValidationError as exc:
        raise ConfigError(f"invalid configuration in {path}: {exc}") from exc
