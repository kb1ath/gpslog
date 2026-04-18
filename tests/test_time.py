"""Unit tests for gpslog._time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from gpslog._time import format_iso, now_iso, parse_iso

pytestmark = pytest.mark.unit


def test_round_trip_utc() -> None:
    dt = datetime(2026, 4, 18, 12, 34, 56, 789_000, tzinfo=UTC)
    s = format_iso(dt)
    assert s == "2026-04-18T12:34:56.789Z"
    assert parse_iso(s) == dt


def test_naive_input_assumed_utc() -> None:
    dt = datetime(2026, 4, 18, 12, 0)
    assert format_iso(dt) == "2026-04-18T12:00:00.000Z"


def test_offset_normalised_to_utc() -> None:
    dt = datetime(2026, 4, 18, 19, 0, tzinfo=UTC).astimezone(
        timezone(offset=_hours(7))
    )
    s = format_iso(dt)
    assert s.endswith("Z")
    assert parse_iso(s).hour == 19


def test_parse_trailing_z() -> None:
    assert parse_iso("2026-01-02T03:04:05Z").tzinfo == UTC


def test_parse_offset() -> None:
    parsed = parse_iso("2026-01-02T10:04:05+07:00")
    assert parsed.tzinfo == UTC
    assert parsed.hour == 3


def test_parse_malformed_raises() -> None:
    with pytest.raises(ValueError):
        parse_iso("not-a-timestamp")


def test_now_iso_has_z_suffix_and_millis() -> None:
    s = now_iso()
    assert s.endswith("Z")
    assert "." in s


def _hours(n: int) -> timedelta:
    return timedelta(hours=n)
