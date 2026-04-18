"""Config resolution — TOML file + env vars + defaults. Layer 0."""

from __future__ import annotations

import logging
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


DEFAULT_GPSD_HOST = "localhost"
DEFAULT_GPSD_PORT = 2947
DEFAULT_MIN_DISTANCE_M = 15.0
DEFAULT_MAX_INTERVAL_S = 60.0


@dataclass(frozen=True)
class Config:
    gpsd_host: str
    gpsd_port: int
    min_distance_m: float
    max_interval_s: float
    data_path: Path

    @property
    def config_dir(self) -> Path:
        return config_dir()


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gpslog"


def data_dir() -> Path:
    override = os.environ.get("GPSLOG_DATA_DIR")
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "gpslog"


def load(config_path: Path | None = None) -> Config:
    """Read ``config.toml`` + apply env overrides + defaults.

    Never raises: any parse/type error is logged to stderr and
    the field falls back to its default.
    """
    path = config_path if config_path is not None else config_dir() / "config.toml"
    raw: dict[str, object] = {}
    if path.is_file():
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            logger.warning("config.toml unreadable, using defaults: %s", exc)
            raw = {}

    gpsd_host = _str_field(raw, "gpsd_host", DEFAULT_GPSD_HOST)
    gpsd_port = _int_field(raw, "gpsd_port", DEFAULT_GPSD_PORT)
    min_distance_m = _float_field(raw, "min_distance_m", DEFAULT_MIN_DISTANCE_M)
    max_interval_s = _float_field(raw, "max_interval_s", DEFAULT_MAX_INTERVAL_S)

    data_path_raw = raw.get("data_path")
    if isinstance(data_path_raw, str) and data_path_raw:
        data_path = Path(data_path_raw).expanduser()
    else:
        data_path = data_dir() / "log.db"

    # Env overrides (common ones only).
    env_host = os.environ.get("GPSLOG_GPSD_HOST")
    if env_host:
        gpsd_host = env_host
    env_port = os.environ.get("GPSLOG_GPSD_PORT")
    if env_port:
        try:
            gpsd_port = int(env_port)
        except ValueError:
            logger.warning("GPSLOG_GPSD_PORT=%r is not an int; ignored", env_port)
    env_data_dir = os.environ.get("GPSLOG_DATA_DIR")
    if env_data_dir:
        data_path = Path(env_data_dir).expanduser() / "log.db"

    return Config(
        gpsd_host=gpsd_host,
        gpsd_port=gpsd_port,
        min_distance_m=min_distance_m,
        max_interval_s=max_interval_s,
        data_path=data_path,
    )


def _str_field(raw: dict[str, object], key: str, default: str) -> str:
    value = raw.get(key, default)
    if isinstance(value, str):
        return value
    logger.warning("config %s=%r is not a string; using default", key, value)
    return default


def _int_field(raw: dict[str, object], key: str, default: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool):
        # tomllib parses true/false as bool (subclass of int); reject explicitly.
        logger.warning("config %s=%r is bool; using default", key, value)
        return default
    if isinstance(value, int):
        return value
    logger.warning("config %s=%r is not an int; using default", key, value)
    return default


def _float_field(raw: dict[str, object], key: str, default: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool):
        logger.warning("config %s=%r is bool; using default", key, value)
        return default
    if isinstance(value, int | float):
        return float(value)
    logger.warning("config %s=%r is not numeric; using default", key, value)
    return default
