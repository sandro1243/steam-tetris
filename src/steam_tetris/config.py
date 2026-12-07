"""Configuration (TOML) and platform directories."""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError

GB = 1024**3


@dataclass
class Config:
    steam_path: str = ""
    steam_command: list[str] = field(default_factory=list)
    exclude_appids: list[int] = field(default_factory=list)
    buffer_percent: float = 10
    buffer_max_gb: float = 20
    system_buffer_percent: float = 15
    system_buffer_max_gb: float = 40
    move_penalty_gb: float = 5
    max_nodes: int = 100_000
    min_gain_gb: float = 10
    min_gain_percent: int = 50
    cleanup_days: int = 90
    shutdown_timeout: float = 60
    uninstall_timeout: float = 300

    def buffer_for(self, total: int, system: bool) -> int:
        percent = self.system_buffer_percent if system else self.buffer_percent
        limit = self.system_buffer_max_gb if system else self.buffer_max_gb
        return int(min(total * percent / 100, limit * GB))


# (section, key) in the file -> attribute
_KEYS = {
    ("steam", "path"): "steam_path",
    ("steam", "command"): "steam_command",
    ("steam", "shutdown_timeout"): "shutdown_timeout",
    ("steam", "uninstall_timeout"): "uninstall_timeout",
    ("buffer", "percent"): "buffer_percent",
    ("buffer", "max_gb"): "buffer_max_gb",
    ("buffer", "system_percent"): "system_buffer_percent",
    ("buffer", "system_max_gb"): "system_buffer_max_gb",
    ("planner", "move_penalty_gb"): "move_penalty_gb",
    ("planner", "max_nodes"): "max_nodes",
    ("planner", "exclude_appids"): "exclude_appids",
    ("optimize", "min_gain_gb"): "min_gain_gb",
    ("optimize", "min_gain_percent"): "min_gain_percent",
    ("cleanup", "days"): "cleanup_days",
}


def _check(name: str, value, default):
    if isinstance(default, str):
        ok = isinstance(value, str)
    elif isinstance(default, list):
        wanted = int if name.endswith("exclude_appids") else str
        ok = isinstance(value, list) and all(type(v) is wanted for v in value)
    else:
        ok = type(value) is int or (isinstance(default, float) and type(value) is float)
        ok = ok and value >= 0 and value != float("inf")
        if ok and "percent" in name:
            ok = value <= 100
    if not ok:
        raise ConfigError(f"Konfiguration: Ungültiger Wert für {name}: {value!r}")
    return value


_FLOATS = {
    "buffer_percent", "buffer_max_gb", "system_buffer_percent", "system_buffer_max_gb",
    "move_penalty_gb", "min_gain_gb", "shutdown_timeout", "uninstall_timeout",
}


def load_config(path: Path, required: bool = False) -> Config:
    config = Config()
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        if required:
            raise ConfigError(f"Konfigurationsdatei nicht gefunden: {path}") from None
        return config
    except (OSError, ValueError) as error:
        raise ConfigError(f"Konfiguration {path} ist nicht lesbar: {error}") from error
    for section, values in data.items():
        if not isinstance(values, dict):
            raise ConfigError(f"Konfiguration: Unbekannter Eintrag {section!r}")
        for key, value in values.items():
            attribute = _KEYS.get((section, key))
            if attribute is None:
                raise ConfigError(f"Konfiguration: Unbekannter Eintrag {section}.{key}")
            default = getattr(config, attribute)
            if attribute in _FLOATS:
                default = float(default)
            setattr(config, attribute, _check(f"{section}.{key}", value, default))
    return config


def config_path() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "steam-tetris" / "config.toml"


def state_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "steam-tetris"
