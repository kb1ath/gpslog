"""Tool implementations — thin wrappers over :mod:`gpslog.store`.

Each tool is a pure function of ``(store_conn, args_dict)``
returning a JSON-serializable result. The MCP server serializes
the result into the ``content: [{type: "text"}]`` envelope.

Argument validation raises :class:`ToolArgumentError` with a
useful message; the server converts that into an ``isError=True``
tool result so the calling agent can recover.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from gpslog._time import now_iso, parse_iso
from gpslog.haversine import haversine_m
from gpslog.store import (
    Fix,
    fix_at,
    fixes_between,
    fixes_near,
    latest_fix,
)

DEFAULT_CURRENT_MAX_AGE_S = 300.0
DEFAULT_AT_MAX_AGE_S = 600.0
DEFAULT_VISIT_MIN_DURATION_S = 300.0
DEFAULT_TIMELINE_DOWNSAMPLE_S = 60.0
DEFAULT_NEAR_LIMIT = 1000


class ToolArgumentError(ValueError):
    """Raised when a tool's arguments fail validation."""


@dataclass(frozen=True)
class ToolSpec:
    """Static description of a tool — name, schema, handler."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[sqlite3.Connection, dict[str, Any]], Any]


def build_tool_specs() -> list[ToolSpec]:
    """Return every tool gpslog exposes."""
    return [
        ToolSpec(
            name="location.current",
            description=(
                "Most recent GPS fix if one was recorded in the last "
                "max_age_s seconds. Returns null otherwise."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "max_age_s": {
                        "type": "number", "minimum": 0,
                        "default": DEFAULT_CURRENT_MAX_AGE_S,
                    },
                },
            },
            handler=_location_current,
        ),
        ToolSpec(
            name="location.at",
            description=(
                "Fix nearest the given timestamp within max_age_s on "
                "either side. Returns null if no fix is within range."
            ),
            input_schema={
                "type": "object",
                "required": ["ts"],
                "properties": {
                    "ts": {"type": "string", "format": "date-time"},
                    "max_age_s": {
                        "type": "number", "minimum": 0,
                        "default": DEFAULT_AT_MAX_AGE_S,
                    },
                },
            },
            handler=_location_at,
        ),
        ToolSpec(
            name="location.near",
            description=(
                "Fixes within radius_m of (lat, lon). Optional since/"
                "until ISO-8601 bounds. Sorted by time ascending."
            ),
            input_schema={
                "type": "object",
                "required": ["lat", "lon", "radius_m"],
                "properties": {
                    "lat": {"type": "number", "minimum": -90, "maximum": 90},
                    "lon": {"type": "number", "minimum": -180, "maximum": 180},
                    "radius_m": {"type": "number", "minimum": 0},
                    "since": {"type": "string"},
                    "until": {"type": "string"},
                    "limit": {
                        "type": "integer", "minimum": 1, "maximum": 100000,
                        "default": DEFAULT_NEAR_LIMIT,
                    },
                },
            },
            handler=_location_near,
        ),
        ToolSpec(
            name="location.visits",
            description=(
                "Contiguous dwell periods within radius_m of (lat, lon). "
                "A visit is a run of in-radius fixes of at least "
                "min_duration_s. Gaps > 2 * max_interval_s end a visit."
            ),
            input_schema={
                "type": "object",
                "required": ["lat", "lon", "radius_m"],
                "properties": {
                    "lat": {"type": "number", "minimum": -90, "maximum": 90},
                    "lon": {"type": "number", "minimum": -180, "maximum": 180},
                    "radius_m": {"type": "number", "minimum": 0},
                    "min_duration_s": {
                        "type": "number", "minimum": 0,
                        "default": DEFAULT_VISIT_MIN_DURATION_S,
                    },
                    "max_gap_s": {
                        "type": "number", "minimum": 0,
                        "default": 120.0,
                    },
                    "since": {"type": "string"},
                    "until": {"type": "string"},
                },
            },
            handler=_location_visits,
        ),
        ToolSpec(
            name="location.timeline",
            description=(
                "Fixes between start and end, bucketed to "
                "downsample_s seconds. Returns one fix per bucket."
            ),
            input_schema={
                "type": "object",
                "required": ["start", "end"],
                "properties": {
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "downsample_s": {
                        "type": "number", "minimum": 1,
                        "default": DEFAULT_TIMELINE_DOWNSAMPLE_S,
                    },
                },
            },
            handler=_location_timeline,
        ),
    ]


# ------ Handlers -----------------------------------------------------


def _location_current(
    conn: sqlite3.Connection, args: dict[str, Any]
) -> dict[str, Any] | None:
    max_age = _float_arg(args, "max_age_s", DEFAULT_CURRENT_MAX_AGE_S, minimum=0)
    fix = latest_fix(conn)
    if fix is None:
        return None
    if _age_s(fix.ts) > max_age:
        return None
    return fix.as_dict()


def _location_at(
    conn: sqlite3.Connection, args: dict[str, Any]
) -> dict[str, Any] | None:
    ts = _str_arg(args, "ts")
    try:
        parse_iso(ts)
    except ValueError as exc:
        raise ToolArgumentError(f"ts is not ISO-8601: {ts!r}") from exc
    max_age = _float_arg(args, "max_age_s", DEFAULT_AT_MAX_AGE_S, minimum=0)
    fix = fix_at(conn, target_ts=ts, max_delta_s=max_age)
    return fix.as_dict() if fix else None


def _location_near(
    conn: sqlite3.Connection, args: dict[str, Any]
) -> list[dict[str, Any]]:
    lat = _float_arg(args, "lat", minimum=-90, maximum=90)
    lon = _float_arg(args, "lon", minimum=-180, maximum=180)
    radius_m = _float_arg(args, "radius_m", minimum=0)
    limit = _int_arg(args, "limit", DEFAULT_NEAR_LIMIT, minimum=1, maximum=100_000)
    since = args.get("since")
    until = args.get("until")
    if since is not None and not isinstance(since, str):
        raise ToolArgumentError("since must be an ISO-8601 string")
    if until is not None and not isinstance(until, str):
        raise ToolArgumentError("until must be an ISO-8601 string")
    fixes = fixes_near(
        conn,
        lat=lat, lon=lon, radius_m=radius_m,
        since=since, until=until, limit=limit,
    )
    return [f.as_dict() for f in fixes]


def _location_visits(
    conn: sqlite3.Connection, args: dict[str, Any]
) -> list[dict[str, Any]]:
    lat = _float_arg(args, "lat", minimum=-90, maximum=90)
    lon = _float_arg(args, "lon", minimum=-180, maximum=180)
    radius_m = _float_arg(args, "radius_m", minimum=0)
    min_duration_s = _float_arg(
        args, "min_duration_s", DEFAULT_VISIT_MIN_DURATION_S, minimum=0
    )
    max_gap_s = _float_arg(args, "max_gap_s", 120.0, minimum=0)
    since = args.get("since")
    until = args.get("until")
    fixes = fixes_near(
        conn,
        lat=lat, lon=lon, radius_m=radius_m,
        since=since if isinstance(since, str) else None,
        until=until if isinstance(until, str) else None,
        limit=100_000,
    )
    return _cluster_visits(
        fixes,
        min_duration_s=min_duration_s,
        max_gap_s=max_gap_s,
    )


def _location_timeline(
    conn: sqlite3.Connection, args: dict[str, Any]
) -> list[dict[str, Any]]:
    start = _str_arg(args, "start")
    end = _str_arg(args, "end")
    downsample_s = _float_arg(
        args, "downsample_s", DEFAULT_TIMELINE_DOWNSAMPLE_S, minimum=1
    )
    try:
        parse_iso(start)
        parse_iso(end)
    except ValueError as exc:
        raise ToolArgumentError(f"start/end must be ISO-8601: {exc}") from exc
    fixes = fixes_between(conn, start=start, end=end)
    return _bucket_timeline(fixes, downsample_s=downsample_s)


# ------ Helpers ------------------------------------------------------


def _cluster_visits(
    fixes: list[Fix], *, min_duration_s: float, max_gap_s: float
) -> list[dict[str, Any]]:
    """Group contiguous in-radius fixes into visit records.

    Callers have already filtered *fixes* by radius, so every
    element here is inside the anchor. Visits break on gaps
    longer than *max_gap_s*; visits shorter than *min_duration_s*
    are dropped.
    """
    if not fixes:
        return []

    visits: list[dict[str, Any]] = []
    run: list[Fix] = [fixes[0]]
    prev_dt = parse_iso(fixes[0].ts)

    def emit(run_fixes: list[Fix]) -> None:
        if not run_fixes:
            return
        entered_dt = parse_iso(run_fixes[0].ts)
        left_dt = parse_iso(run_fixes[-1].ts)
        duration = (left_dt - entered_dt).total_seconds()
        if duration < min_duration_s:
            return
        avg_lat = sum(f.lat for f in run_fixes) / len(run_fixes)
        avg_lon = sum(f.lon for f in run_fixes) / len(run_fixes)
        visits.append(
            {
                "entered_at": run_fixes[0].ts,
                "left_at": run_fixes[-1].ts,
                "duration_s": duration,
                "center": [avg_lat, avg_lon],
                "fixes_count": len(run_fixes),
            }
        )

    for fix in fixes[1:]:
        dt = parse_iso(fix.ts)
        gap = (dt - prev_dt).total_seconds()
        if gap > max_gap_s:
            emit(run)
            run = [fix]
        else:
            run.append(fix)
        prev_dt = dt
    emit(run)
    return visits


def _bucket_timeline(
    fixes: list[Fix], *, downsample_s: float
) -> list[dict[str, Any]]:
    """Keep the first fix in each ``downsample_s`` bucket since epoch."""
    if not fixes:
        return []
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for fix in fixes:
        try:
            epoch = parse_iso(fix.ts).timestamp()
        except ValueError:
            continue
        bucket = int(epoch // downsample_s)
        if bucket in seen:
            continue
        seen.add(bucket)
        out.append(fix.as_dict())
    return out


def _age_s(ts: str) -> float:
    from datetime import UTC, datetime

    try:
        return (datetime.now(tz=UTC) - parse_iso(ts)).total_seconds()
    except ValueError:
        return float("inf")


# ------ Argument validation -----------------------------------------


def _float_arg(
    args: dict[str, Any],
    name: str,
    default: float | None = None,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if name not in args:
        if default is None:
            raise ToolArgumentError(f"missing required arg {name!r}")
        return float(default)
    value = args[name]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ToolArgumentError(f"{name} must be numeric, got {value!r}")
    f = float(value)
    if minimum is not None and f < minimum:
        raise ToolArgumentError(f"{name}={f} below minimum {minimum}")
    if maximum is not None and f > maximum:
        raise ToolArgumentError(f"{name}={f} above maximum {maximum}")
    return f


def _int_arg(
    args: dict[str, Any],
    name: str,
    default: int | None = None,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if name not in args:
        if default is None:
            raise ToolArgumentError(f"missing required arg {name!r}")
        return int(default)
    value = args[name]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolArgumentError(f"{name} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ToolArgumentError(f"{name}={value} below minimum {minimum}")
    if maximum is not None and value > maximum:
        raise ToolArgumentError(f"{name}={value} above maximum {maximum}")
    return int(value)


def _str_arg(args: dict[str, Any], name: str) -> str:
    if name not in args:
        raise ToolArgumentError(f"missing required arg {name!r}")
    value = args[name]
    if not isinstance(value, str) or not value:
        raise ToolArgumentError(f"{name} must be a non-empty string")
    return value


# Kept for test introspection / debug logs.
__all__ = [
    "ToolArgumentError",
    "ToolSpec",
    "build_tool_specs",
    "now_iso",
    "haversine_m",
]
