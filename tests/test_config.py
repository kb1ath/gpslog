"""Unit tests for gpslog.config."""

from __future__ import annotations

from pathlib import Path

import pytest

from gpslog import config as cfg

pytestmark = pytest.mark.unit


def test_defaults_when_no_file(tmp_path: Path) -> None:
    c = cfg.load(tmp_path / "does_not_exist.toml")
    assert c.gpsd_host == cfg.DEFAULT_GPSD_HOST
    assert c.gpsd_port == cfg.DEFAULT_GPSD_PORT
    assert c.min_distance_m == cfg.DEFAULT_MIN_DISTANCE_M
    assert c.max_interval_s == cfg.DEFAULT_MAX_INTERVAL_S


def test_file_values_applied(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '\n'.join([
            'gpsd_host = "otherhost"',
            'gpsd_port = 1234',
            'min_distance_m = 5.0',
            'max_interval_s = 30',
            'data_path = "/tmp/custom.db"',
        ])
    )
    c = cfg.load(path)
    assert c.gpsd_host == "otherhost"
    assert c.gpsd_port == 1234
    assert c.min_distance_m == 5.0
    assert c.max_interval_s == 30.0
    assert c.data_path == Path("/tmp/custom.db")


def test_malformed_toml_falls_back(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("this = is not = valid toml =")
    c = cfg.load(path)
    assert c.gpsd_host == cfg.DEFAULT_GPSD_HOST


def test_wrong_type_falls_back_per_field(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        'gpsd_host = 42\n'
        'min_distance_m = "hello"\n'
    )
    c = cfg.load(path)
    assert c.gpsd_host == cfg.DEFAULT_GPSD_HOST
    assert c.min_distance_m == cfg.DEFAULT_MIN_DISTANCE_M


def test_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GPSLOG_GPSD_HOST", "env-host")
    monkeypatch.setenv("GPSLOG_GPSD_PORT", "9999")
    monkeypatch.setenv("GPSLOG_DATA_DIR", str(tmp_path))
    c = cfg.load(tmp_path / "missing.toml")
    assert c.gpsd_host == "env-host"
    assert c.gpsd_port == 9999
    assert c.data_path == tmp_path / "log.db"


def test_invalid_env_port_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GPSLOG_GPSD_PORT", "abc")
    c = cfg.load(tmp_path / "missing.toml")
    assert c.gpsd_port == cfg.DEFAULT_GPSD_PORT
