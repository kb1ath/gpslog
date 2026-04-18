"""Integration tests for gpslog.mcp.tools — invoke each handler
against a seeded in-memory store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gpslog._time import format_iso, now_iso
from gpslog.mcp.tools import ToolArgumentError, build_tool_specs
from gpslog.store import Fix, append_fix, open_db

pytestmark = pytest.mark.integration


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "log.db"
    c = open_db(db)
    yield c
    c.close()


def _specs() -> dict[str, object]:
    return {s.name: s for s in build_tool_specs()}


def _seed(conn, fixes: list[tuple[str, float, float]]) -> None:
    for ts, lat, lon in fixes:
        append_fix(conn, Fix(ts=ts, lat=lat, lon=lon, accuracy_m=5.0, source="gpsd"))


def test_current_returns_latest_when_fresh(conn) -> None:
    fresh_ts = now_iso()
    _seed(conn, [(fresh_ts, 10.0, 106.0)])
    spec = _specs()["location.current"]
    result = spec.handler(conn, {"max_age_s": 300})
    assert result is not None
    assert result["lat"] == 10.0


def test_current_returns_none_when_stale(conn) -> None:
    stale = format_iso(datetime.now(tz=UTC) - timedelta(hours=2))
    _seed(conn, [(stale, 10.0, 106.0)])
    spec = _specs()["location.current"]
    assert spec.handler(conn, {"max_age_s": 300}) is None


def test_current_empty_store(conn) -> None:
    spec = _specs()["location.current"]
    assert spec.handler(conn, {}) is None


def test_at_returns_nearest_within_window(conn) -> None:
    _seed(conn, [
        ("2026-04-18T00:00:00.000Z", 10.0, 106.0),
        ("2026-04-18T00:10:00.000Z", 11.0, 107.0),
    ])
    spec = _specs()["location.at"]
    result = spec.handler(conn, {"ts": "2026-04-18T00:01:00.000Z", "max_age_s": 120})
    assert result is not None
    assert result["lat"] == 10.0


def test_at_missing_ts_raises(conn) -> None:
    spec = _specs()["location.at"]
    with pytest.raises(ToolArgumentError):
        spec.handler(conn, {})


def test_at_bad_timestamp_raises(conn) -> None:
    spec = _specs()["location.at"]
    with pytest.raises(ToolArgumentError):
        spec.handler(conn, {"ts": "banana"})


def test_near_filters_and_orders(conn) -> None:
    _seed(conn, [
        ("2026-04-18T00:00:00.000Z", 10.0005, 106.0),  # within 200m
        ("2026-04-18T00:01:00.000Z", 10.0, 106.009),    # too far
        ("2026-04-18T00:02:00.000Z", 10.0003, 106.0001),  # within 200m
    ])
    spec = _specs()["location.near"]
    result = spec.handler(
        conn, {"lat": 10.0, "lon": 106.0, "radius_m": 200.0}
    )
    assert len(result) == 2
    assert result[0]["ts"] < result[1]["ts"]


def test_near_rejects_out_of_range(conn) -> None:
    spec = _specs()["location.near"]
    with pytest.raises(ToolArgumentError):
        spec.handler(conn, {"lat": 999, "lon": 0, "radius_m": 100})


def test_visits_collapses_contiguous_run(conn) -> None:
    # Six 1-minute-spaced fixes at (10.0, 106.0) = 5 min duration.
    _seed(conn, [
        (f"2026-04-18T00:0{i}:00.000Z", 10.0, 106.0) for i in range(6)
    ])
    spec = _specs()["location.visits"]
    result = spec.handler(
        conn,
        {"lat": 10.0, "lon": 106.0, "radius_m": 50.0, "min_duration_s": 60.0},
    )
    assert len(result) == 1
    assert result[0]["fixes_count"] == 6
    assert result[0]["duration_s"] == 300.0


def test_visits_splits_on_gap(conn) -> None:
    _seed(conn, [
        ("2026-04-18T00:00:00.000Z", 10.0, 106.0),
        ("2026-04-18T00:01:00.000Z", 10.0, 106.0),
        # 20-min gap
        ("2026-04-18T00:21:00.000Z", 10.0, 106.0),
        ("2026-04-18T00:22:00.000Z", 10.0, 106.0),
    ])
    spec = _specs()["location.visits"]
    result = spec.handler(
        conn,
        {
            "lat": 10.0, "lon": 106.0, "radius_m": 50.0,
            "min_duration_s": 30.0, "max_gap_s": 120.0,
        },
    )
    assert len(result) == 2


def test_visits_drops_short_runs(conn) -> None:
    _seed(conn, [
        ("2026-04-18T00:00:00.000Z", 10.0, 106.0),
        ("2026-04-18T00:00:10.000Z", 10.0, 106.0),
    ])
    spec = _specs()["location.visits"]
    result = spec.handler(
        conn,
        {
            "lat": 10.0, "lon": 106.0, "radius_m": 50.0,
            "min_duration_s": 60.0, "max_gap_s": 120.0,
        },
    )
    assert result == []


def test_timeline_buckets_to_downsample(conn) -> None:
    _seed(conn, [
        ("2026-04-18T00:00:00.000Z", 10.0, 106.0),
        ("2026-04-18T00:00:15.000Z", 10.0, 106.0),   # same 60s bucket
        ("2026-04-18T00:00:45.000Z", 10.0, 106.0),   # same bucket
        ("2026-04-18T00:01:10.000Z", 10.0, 106.0),   # next bucket
        ("2026-04-18T00:02:20.000Z", 10.0, 106.0),   # another
    ])
    spec = _specs()["location.timeline"]
    result = spec.handler(
        conn,
        {
            "start": "2026-04-18T00:00:00.000Z",
            "end": "2026-04-18T00:10:00.000Z",
            "downsample_s": 60,
        },
    )
    assert len(result) == 3


def test_timeline_bad_timestamps_raise(conn) -> None:
    spec = _specs()["location.timeline"]
    with pytest.raises(ToolArgumentError):
        spec.handler(conn, {"start": "nope", "end": "also-nope"})


def test_build_specs_exposes_five_tools() -> None:
    names = {s.name for s in build_tool_specs()}
    assert names == {
        "location.current", "location.at", "location.near",
        "location.visits", "location.timeline",
    }
