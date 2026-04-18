"""SQLite store for GPS fixes. Layer 0.

Single table ``fixes`` with an index on ``ts`` and a loose index
on ``(lat, lon)`` for bounding-box prefiltering. No DELETE/UPDATE
paths — this store is append-only. Retention is a separate job.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from gpslog._time import now_iso
from gpslog.haversine import bounding_box, haversine_m

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS fixes (
    ts          TEXT NOT NULL,
    lat         REAL NOT NULL,
    lon         REAL NOT NULL,
    accuracy_m  REAL,
    source      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fixes_ts ON fixes(ts);
CREATE INDEX IF NOT EXISTS idx_fixes_latlon ON fixes(lat, lon);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass(frozen=True)
class Fix:
    """A single recorded GPS fix."""

    ts: str
    lat: float
    lon: float
    accuracy_m: float | None
    source: str

    def as_dict(self) -> dict[str, object]:
        return {
            "ts": self.ts,
            "lat": self.lat,
            "lon": self.lon,
            "accuracy_m": self.accuracy_m,
            "source": self.source,
        }


def open_db(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    """Open *path* with WAL + FK + schema applied.

    Parent directories are created on demand. ``read_only=True``
    opens in ``mode=ro`` — used by the MCP server.
    """
    path = Path(path).expanduser()
    if not read_only:
        path.parent.mkdir(parents=True, exist_ok=True)
    if read_only:
        uri = f"file:{path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    else:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    if not read_only:
        _apply_schema(conn)
    return conn


def _apply_schema(conn: sqlite3.Connection) -> None:
    with conn:
        conn.executescript(SCHEMA_SQL)
        existing = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?)",
                ("schema_version", str(SCHEMA_VERSION)),
            )
            conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?)",
                ("created_at", now_iso()),
            )


@contextmanager
def connect(path: Path, *, read_only: bool = False) -> Iterator[sqlite3.Connection]:
    """Context-manager variant of :func:`open_db` — closes on exit."""
    conn = open_db(path, read_only=read_only)
    try:
        yield conn
    finally:
        conn.close()


def append_fix(conn: sqlite3.Connection, fix: Fix) -> None:
    """Insert a fix. No dedup — dupes are allowed by design."""
    with conn:
        conn.execute(
            "INSERT INTO fixes(ts, lat, lon, accuracy_m, source) "
            "VALUES (?, ?, ?, ?, ?)",
            (fix.ts, fix.lat, fix.lon, fix.accuracy_m, fix.source),
        )


def latest_fix(conn: sqlite3.Connection) -> Fix | None:
    row = conn.execute(
        "SELECT ts, lat, lon, accuracy_m, source FROM fixes "
        "ORDER BY ts DESC LIMIT 1"
    ).fetchone()
    return _row_to_fix(row) if row else None


def fix_at(
    conn: sqlite3.Connection, *, target_ts: str, max_delta_s: float
) -> Fix | None:
    """Return the fix whose ``ts`` is closest to *target_ts*.

    Rejects if the closest fix is farther than ``max_delta_s``
    seconds from *target_ts* on either side. ISO strings compare
    lexically-correct when UTC with `Z` (which is what we write),
    so we can use SQL ORDER BY + a tiny Python pick to find the
    neighbour on each side without a custom collation.
    """
    from gpslog._time import parse_iso

    try:
        target_dt = parse_iso(target_ts)
    except ValueError:
        return None

    before = conn.execute(
        "SELECT ts, lat, lon, accuracy_m, source FROM fixes "
        "WHERE ts <= ? ORDER BY ts DESC LIMIT 1",
        (target_ts,),
    ).fetchone()
    after = conn.execute(
        "SELECT ts, lat, lon, accuracy_m, source FROM fixes "
        "WHERE ts > ? ORDER BY ts ASC LIMIT 1",
        (target_ts,),
    ).fetchone()

    candidates: list[tuple[float, Fix]] = []
    for row in (before, after):
        if row is None:
            continue
        fix = _row_to_fix(row)
        try:
            delta = abs((parse_iso(fix.ts) - target_dt).total_seconds())
        except ValueError:
            continue
        if delta <= max_delta_s:
            candidates.append((delta, fix))
    if not candidates:
        return None
    candidates.sort(key=lambda t: t[0])
    return candidates[0][1]


def fixes_near(
    conn: sqlite3.Connection,
    *,
    lat: float,
    lon: float,
    radius_m: float,
    since: str | None = None,
    until: str | None = None,
    limit: int = 1000,
) -> list[Fix]:
    min_lat, max_lat, min_lon, max_lon = bounding_box(lat, lon, radius_m)
    sql = [
        "SELECT ts, lat, lon, accuracy_m, source FROM fixes",
        "WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
    ]
    params: list[object] = [min_lat, max_lat, min_lon, max_lon]
    if since is not None:
        sql.append("AND ts >= ?")
        params.append(since)
    if until is not None:
        sql.append("AND ts <= ?")
        params.append(until)
    sql.append("ORDER BY ts ASC LIMIT ?")
    params.append(int(limit))

    rows = conn.execute(" ".join(sql), params).fetchall()
    out: list[Fix] = []
    for row in rows:
        if haversine_m(lat, lon, row["lat"], row["lon"]) <= radius_m:
            out.append(_row_to_fix(row))
    return out


def fixes_between(
    conn: sqlite3.Connection, *, start: str, end: str, limit: int = 100_000
) -> list[Fix]:
    rows = conn.execute(
        "SELECT ts, lat, lon, accuracy_m, source FROM fixes "
        "WHERE ts >= ? AND ts <= ? ORDER BY ts ASC LIMIT ?",
        (start, end, int(limit)),
    ).fetchall()
    return [_row_to_fix(r) for r in rows]


def count_fixes(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM fixes").fetchone()
    return int(row["n"]) if row else 0


def _row_to_fix(row: sqlite3.Row) -> Fix:
    accuracy = row["accuracy_m"]
    return Fix(
        ts=row["ts"],
        lat=float(row["lat"]),
        lon=float(row["lon"]),
        accuracy_m=(float(accuracy) if accuracy is not None else None),
        source=row["source"],
    )
