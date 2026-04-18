"""Great-circle distance in meters.

Layer 0. Pure function, no dependencies.
"""

from __future__ import annotations

import math

EARTH_RADIUS_M: float = 6_371_000.0


def haversine_m(
    lat1: float, lon1: float, lat2: float, lon2: float
) -> float:
    """Distance between two (lat, lon) points in meters.

    Uses the haversine formula — accurate enough for our
    downsample + visit-detection use case where we care about
    tens of meters at most.
    """
    rlat1 = math.radians(lat1)
    rlat2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.asin(min(1.0, math.sqrt(a)))
    return EARTH_RADIUS_M * c


def bounding_box(
    lat: float, lon: float, radius_m: float
) -> tuple[float, float, float, float]:
    """Return (min_lat, max_lat, min_lon, max_lon) covering *radius_m*.

    Used as a cheap SQL prefilter before Haversine refinement.
    Widens the longitude delta to compensate for latitude
    convergence near the poles; caps the absolute box at
    ``lat ± 90`` to avoid invalid ranges.
    """
    dlat_deg = radius_m / 111_320.0
    # 111_320 * cos(lat) is meters per degree of longitude; guard
    # against division-by-zero near the poles.
    cos_lat = max(math.cos(math.radians(lat)), 1e-6)
    dlon_deg = radius_m / (111_320.0 * cos_lat)
    return (
        max(-90.0, lat - dlat_deg),
        min(90.0, lat + dlat_deg),
        lon - dlon_deg,
        lon + dlon_deg,
    )
