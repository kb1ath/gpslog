"""Unit tests for gpslog.daemon — downsample rules + process_stream."""

from __future__ import annotations

from pathlib import Path

import pytest

from gpslog.daemon import (
    DownsampleState,
    process_stream,
    should_log,
    tpv_to_fix,
)
from gpslog.store import Fix, count_fixes, open_db

pytestmark = pytest.mark.unit


def _tpv(
    *, lat: float | None, lon: float | None, ts: str, mode: int = 3,
    accuracy: float | None = 5.0,
) -> dict[str, object]:
    return {"lat": lat, "lon": lon, "ts": ts, "mode": mode, "accuracy_m": accuracy}


def test_drop_when_mode_below_2() -> None:
    assert not should_log(
        tpv=_tpv(lat=10.0, lon=106.0, ts="2026-04-18T00:00:00.000Z", mode=1),
        state=DownsampleState(),
        min_distance_m=15.0,
        max_interval_s=60.0,
    )


def test_drop_placeholder_zero_zero() -> None:
    assert not should_log(
        tpv=_tpv(lat=0.0, lon=0.0, ts="2026-04-18T00:00:00.000Z"),
        state=DownsampleState(),
        min_distance_m=15.0,
        max_interval_s=60.0,
    )


def test_first_fix_always_logged() -> None:
    assert should_log(
        tpv=_tpv(lat=10.0, lon=106.0, ts="2026-04-18T00:00:00.000Z"),
        state=DownsampleState(),
        min_distance_m=15.0,
        max_interval_s=60.0,
    )


def test_small_movement_under_distance_threshold_dropped() -> None:
    prev = Fix(
        ts="2026-04-18T00:00:00.000Z",
        lat=10.0, lon=106.0, accuracy_m=5.0, source="gpsd",
    )
    # ~1 m away, well under 15 m threshold. Also only 10 s later.
    tpv = _tpv(lat=10.0 + 1e-5, lon=106.0, ts="2026-04-18T00:00:10.000Z")
    assert not should_log(
        tpv=tpv, state=DownsampleState(last_fix=prev),
        min_distance_m=15.0, max_interval_s=60.0,
    )


def test_distance_trigger_logs() -> None:
    prev = Fix(
        ts="2026-04-18T00:00:00.000Z",
        lat=10.0, lon=106.0, accuracy_m=5.0, source="gpsd",
    )
    # ~22 m away.
    tpv = _tpv(lat=10.0 + 0.0002, lon=106.0, ts="2026-04-18T00:00:10.000Z")
    assert should_log(
        tpv=tpv, state=DownsampleState(last_fix=prev),
        min_distance_m=15.0, max_interval_s=60.0,
    )


def test_time_trigger_logs_when_stationary() -> None:
    prev = Fix(
        ts="2026-04-18T00:00:00.000Z",
        lat=10.0, lon=106.0, accuracy_m=5.0, source="gpsd",
    )
    # Same place but 120 s later.
    tpv = _tpv(lat=10.0, lon=106.0, ts="2026-04-18T00:02:00.000Z")
    assert should_log(
        tpv=tpv, state=DownsampleState(last_fix=prev),
        min_distance_m=15.0, max_interval_s=60.0,
    )


def test_no_lat_or_lon_dropped() -> None:
    assert not should_log(
        tpv=_tpv(lat=None, lon=None, ts="2026-04-18T00:00:00.000Z"),
        state=DownsampleState(),
        min_distance_m=15.0,
        max_interval_s=60.0,
    )


def test_tpv_to_fix_preserves_fields() -> None:
    tpv = _tpv(lat=10.5, lon=106.5, ts="2026-04-18T00:00:00.000Z", accuracy=8.0)
    fix = tpv_to_fix(tpv)
    assert fix.lat == 10.5
    assert fix.lon == 106.5
    assert fix.accuracy_m == 8.0
    assert fix.source == "gpsd"


def test_process_stream_persists_accepted_fixes(tmp_path: Path) -> None:
    db = tmp_path / "log.db"
    conn = open_db(db)
    stream = [
        _tpv(lat=10.0, lon=106.0, ts="2026-04-18T00:00:00.000Z"),
        _tpv(lat=10.0 + 1e-5, lon=106.0, ts="2026-04-18T00:00:10.000Z"),  # too close
        _tpv(lat=10.0, lon=106.0, ts="2026-04-18T00:02:00.000Z"),  # time trigger
        _tpv(lat=10.0, lon=106.0, ts="2026-04-18T00:02:30.000Z", mode=1),  # no-lock
    ]
    logged = process_stream(
        stream=iter(stream),
        state=DownsampleState(),
        conn=conn,
        min_distance_m=15.0,
        max_interval_s=60.0,
    )
    assert logged == 2
    assert count_fixes(conn) == 2
    conn.close()
