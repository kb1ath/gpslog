"""Unit tests for gpslog.haversine."""

from __future__ import annotations

import math

import pytest

from gpslog.haversine import bounding_box, haversine_m

pytestmark = pytest.mark.unit


def test_same_point_is_zero() -> None:
    assert haversine_m(10.0, 106.0, 10.0, 106.0) == pytest.approx(0.0)


def test_saigon_to_hanoi_is_about_1160_km() -> None:
    saigon = (10.7769, 106.7009)
    hanoi = (21.0278, 105.8342)
    d = haversine_m(*saigon, *hanoi)
    assert 1_140_000 < d < 1_180_000


def test_symmetric() -> None:
    a = (10.0, 106.0)
    b = (10.001, 106.001)
    assert haversine_m(*a, *b) == pytest.approx(haversine_m(*b, *a))


def test_short_distance_reasonable() -> None:
    # ~1 m at the equator in longitude is roughly 1 m.
    d = haversine_m(0.0, 0.0, 0.0, 1 / 111_320.0)
    assert 0.9 < d < 1.1


def test_bounding_box_widens_with_latitude() -> None:
    # 100 m at the equator and at 60° lat — lon delta should roughly double.
    eq = bounding_box(0.0, 0.0, 100.0)
    hi = bounding_box(60.0, 0.0, 100.0)
    eq_lon_span = eq[3] - eq[2]
    hi_lon_span = hi[3] - hi[2]
    assert hi_lon_span > eq_lon_span * 1.8


def test_bounding_box_caps_latitude() -> None:
    box = bounding_box(89.99, 0.0, 5_000.0)
    assert box[1] <= 90.0
    assert box[0] >= -90.0
    # Not collapsed to zero even at extreme latitude.
    assert box[3] > box[2]


def test_bounding_box_spans_expected_lat() -> None:
    # ~100 m lat delta: roughly 0.0009°.
    box = bounding_box(10.0, 106.0, 100.0)
    assert math.isclose(box[1] - box[0], 200 / 111_320.0, rel_tol=1e-3)
