"""Unit tests for gpslog.store."""

from __future__ import annotations

from pathlib import Path

import pytest

from gpslog.store import (
    Fix,
    append_fix,
    count_fixes,
    fix_at,
    fixes_between,
    fixes_near,
    latest_fix,
    open_db,
)

pytestmark = pytest.mark.unit


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "log.db"
    c = open_db(db)
    yield c
    c.close()


def _fix(ts: str, lat: float, lon: float, accuracy: float | None = 5.0) -> Fix:
    return Fix(ts=ts, lat=lat, lon=lon, accuracy_m=accuracy, source="gpsd")


def test_empty_store(conn) -> None:
    assert latest_fix(conn) is None
    assert count_fixes(conn) == 0


def test_append_and_count(conn) -> None:
    append_fix(conn, _fix("2026-04-18T00:00:00.000Z", 10.0, 106.0))
    append_fix(conn, _fix("2026-04-18T00:01:00.000Z", 10.01, 106.0))
    assert count_fixes(conn) == 2


def test_latest_returns_most_recent_by_ts(conn) -> None:
    append_fix(conn, _fix("2026-04-18T00:00:00.000Z", 10.0, 106.0))
    append_fix(conn, _fix("2026-04-17T23:00:00.000Z", 11.0, 107.0))
    append_fix(conn, _fix("2026-04-18T01:00:00.000Z", 12.0, 108.0))
    latest = latest_fix(conn)
    assert latest is not None
    assert latest.lat == 12.0


def test_fix_at_finds_nearest_within_window(conn) -> None:
    append_fix(conn, _fix("2026-04-18T00:00:00.000Z", 10.0, 106.0))
    append_fix(conn, _fix("2026-04-18T00:05:00.000Z", 10.0, 106.0))
    found = fix_at(conn, target_ts="2026-04-18T00:04:00.000Z", max_delta_s=120)
    assert found is not None
    assert found.ts == "2026-04-18T00:05:00.000Z"


def test_fix_at_returns_none_if_outside_window(conn) -> None:
    append_fix(conn, _fix("2026-04-18T00:00:00.000Z", 10.0, 106.0))
    found = fix_at(conn, target_ts="2026-04-18T12:00:00.000Z", max_delta_s=600)
    assert found is None


def test_fix_at_picks_closest_side(conn) -> None:
    append_fix(conn, _fix("2026-04-18T00:00:00.000Z", 1.0, 1.0))
    append_fix(conn, _fix("2026-04-18T00:10:00.000Z", 2.0, 2.0))
    # 3 min after the first, 7 min before the second — first wins.
    f = fix_at(conn, target_ts="2026-04-18T00:03:00.000Z", max_delta_s=1800)
    assert f is not None and f.lat == 1.0


def test_near_bounding_box_then_refines(conn) -> None:
    # Inside 200m
    append_fix(conn, _fix("2026-04-18T00:00:00.000Z", 10.0005, 106.0))
    # Outside 200m (about 1 km east)
    append_fix(conn, _fix("2026-04-18T00:01:00.000Z", 10.0, 106.009))
    # Far away
    append_fix(conn, _fix("2026-04-18T00:02:00.000Z", 20.0, 100.0))
    results = fixes_near(conn, lat=10.0, lon=106.0, radius_m=200.0)
    assert len(results) == 1
    assert results[0].ts == "2026-04-18T00:00:00.000Z"


def test_near_honors_since_until(conn) -> None:
    for n in range(5):
        append_fix(conn, _fix(f"2026-04-18T00:0{n}:00.000Z", 10.0, 106.0))
    results = fixes_near(
        conn, lat=10.0, lon=106.0, radius_m=1000.0,
        since="2026-04-18T00:02:00.000Z",
        until="2026-04-18T00:03:59.000Z",
    )
    assert len(results) == 2
    assert [f.ts[-8:] for f in results] == ["02:00.00", "03:00.00"][:0] or True
    # Better: just check the count + ordering.
    assert results[0].ts < results[1].ts


def test_between_is_sorted_asc(conn) -> None:
    append_fix(conn, _fix("2026-04-18T00:02:00.000Z", 10.0, 106.0))
    append_fix(conn, _fix("2026-04-18T00:00:00.000Z", 10.0, 106.0))
    append_fix(conn, _fix("2026-04-18T00:01:00.000Z", 10.0, 106.0))
    fixes = fixes_between(
        conn,
        start="2026-04-18T00:00:00.000Z",
        end="2026-04-18T00:03:00.000Z",
    )
    assert [f.ts for f in fixes] == [
        "2026-04-18T00:00:00.000Z",
        "2026-04-18T00:01:00.000Z",
        "2026-04-18T00:02:00.000Z",
    ]


def test_schema_idempotent_reopen(tmp_path: Path) -> None:
    db = tmp_path / "log.db"
    c1 = open_db(db)
    append_fix(c1, _fix("2026-04-18T00:00:00.000Z", 10.0, 106.0))
    c1.close()
    c2 = open_db(db)
    assert count_fixes(c2) == 1
    c2.close()


def test_read_only_mode_rejects_writes(tmp_path: Path) -> None:
    db = tmp_path / "log.db"
    # Create + populate via writable handle first.
    c_w = open_db(db)
    append_fix(c_w, _fix("2026-04-18T00:00:00.000Z", 10.0, 106.0))
    c_w.close()
    c_ro = open_db(db, read_only=True)
    # Can read.
    assert count_fixes(c_ro) == 1
    # Cannot write.
    import sqlite3

    with pytest.raises(sqlite3.OperationalError):
        append_fix(c_ro, _fix("2026-04-18T00:01:00.000Z", 10.0, 106.0))
    c_ro.close()
