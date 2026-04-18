# gpslog — project contract

Single-doc design for the gpslog daemon + MCP server. No
session ritual yet; if the project grows we'll shard into
`sessions/NN-*/CONTRACT.md` like magicnotesurface.

## Goal

Make "where was I at 3pm yesterday?" a one-MCP-call question.
Run a background daemon that reads `gpsd`, downsamples, and
writes fixes to SQLite. Expose the log to any MCP client via
a stdio server.

## Architecture

```
[BT GPS puck] → rfcomm0 → gpsd → gpslog (daemon) → ~/.local/share/gpslog/log.db
                                                        ↑
                                          gpslog-mcp (stdio) ← MCP clients
                                              (magicnote, Claude Desktop, …)
```

Two processes, one database. The daemon is append-mostly; the
MCP server is read-only (plus the two `location.*` admin-ish
tools below, if added — deferred).

## Modules

| Module | Layer | Role |
|---|---|---|
| `gpslog.store` | 0 | SQLite schema + append + range queries. |
| `gpslog.haversine` | 0 | Great-circle distance. |
| `gpslog._time` | 0 | ISO-8601 parse / format (UTC). |
| `gpslog.config` | 0 | TOML + env resolution. |
| `gpslog.gpsd_client` | 1 | `localhost:2947` TCP JSON reader. |
| `gpslog.daemon` | 1 | Downsample + forward to store. |
| `gpslog.mcp.server` | 1 | JSON-RPC stdio, handshake, dispatch. |
| `gpslog.mcp.tools` | 1 | Tool impls, thin wrappers over store. |

## Schema

```sql
CREATE TABLE fixes (
    ts          TEXT NOT NULL,   -- ISO-8601 UTC, from gpsd TPV.time
    lat         REAL NOT NULL,
    lon         REAL NOT NULL,
    accuracy_m  REAL,             -- epx/epy max if both present; else NULL
    source      TEXT NOT NULL     -- "gpsd" for now; future "manual", "import"
);
CREATE INDEX idx_fixes_ts ON fixes(ts);
CREATE INDEX idx_fixes_latlon ON fixes(lat, lon);

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
-- meta rows: schema_version=1, created_at=...
```

No PRIMARY KEY on `fixes` (duplicates are fine; ts can repeat
within the same second). Index is enough — we never UPDATE or
DELETE rows (retention is a separate job, deferred).

## Downsampling

The daemon keeps the last-logged fix in memory. On each incoming
TPV:

- **Drop** if `lat == 0 and lon == 0` (gpsd placeholder).
- **Drop** if `mode < 2` (no 2D lock).
- **Log** if `last_fix is None`.
- **Log** if `haversine(last, new) >= min_distance_m`
  (default 15 m).
- **Log** if `(new.ts - last.ts) >= max_interval_s`
  (default 60 s).
- Otherwise drop.

The "stationary still logs one per minute" floor is what makes
`location.visits` able to detect dwell — without periodic
anchor fixes we couldn't distinguish "phone off" from
"parked in one spot".

## gpsd protocol

Send `?WATCH={"enable":true,"json":true};\n` on connect.
Parse newline-delimited JSON. Useful classes:

- `TPV` — `mode` (0/1/2/3), `time` (ISO-8601), `lat`, `lon`,
  `epx`, `epy`, `alt`, `speed`, `track`.
- `SKY` — satellites; ignored for v0.
- `VERSION`, `DEVICES`, `WATCH` — handshake; ignored.

Accuracy: `max(epx, epy)` when both present and numeric;
else `None`.

## MCP tools

### `location.current`

```
args: { "max_age_s": 300 }
returns: { ts, lat, lon, accuracy_m, source } | null
```

Most recent fix. `null` if none in the last `max_age_s`
seconds. Default 5 min — longer than that and the puck is
probably off or out of sky view.

### `location.at`

```
args: { "ts": "2026-04-18T15:00:00Z", "max_age_s": 600 }
returns: { ts, lat, lon, accuracy_m, source } | null
```

Nearest fix to `ts` within `max_age_s` on either side. `null`
if no fix within the window. Default 10 min — matches the
typical photo-EXIF/card-stamp use case.

### `location.near`

```
args: {
  "lat": 10.77,
  "lon": 106.70,
  "radius_m": 200.0,
  "since": "2026-04-01T00:00:00Z",   // optional
  "until": "2026-04-18T00:00:00Z",   // optional
  "limit": 1000
}
returns: [{ ts, lat, lon, accuracy_m, source }]
```

Bounding-box prefilter in SQL, Haversine refinement in Python.
Sorted by `ts` ASC.

### `location.visits`

```
args: {
  "lat": 10.77,
  "lon": 106.70,
  "radius_m": 150.0,
  "min_duration_s": 300,
  "since": "...", "until": "..."
}
returns: [{ entered_at, left_at, duration_s, center: [lat,lon], fixes_count }]
```

Walk the in-radius subset by time. A **visit** is a contiguous
run of fixes within `radius_m` of the anchor, where
`left_at - entered_at >= min_duration_s`. A gap of
`2 * max_interval_s` (default 120 s) between consecutive
in-radius fixes ends the visit.

### `location.timeline`

```
args: {
  "start": "2026-04-18T00:00:00Z",
  "end":   "2026-04-18T23:59:59Z",
  "downsample_s": 60
}
returns: [{ ts, lat, lon, accuracy_m, source }]
```

Fixes in `[start, end]`, bucketed to `downsample_s` seconds —
one fix per bucket (the first one seen). Default 60 s bucket
caps a full day at 1440 rows.

## MCP server shape

Mirror of `magicnotelinux/mcp/server.py`:

- JSON-RPC 2.0 over newline-delimited stdio.
- Protocol version `2024-11-05`.
- Methods: `initialize`, `tools/list`, `tools/call`.
- Tool names stay in canonical dot form (`location.at`).
- Unknown methods return `-32601`.
- Tool exceptions → `{isError: true, content: [{type:"text",
  text: str(exc)}]}`.
- **stderr only for logging.** Stdout is sacred.

## Config

TOML at `~/.config/gpslog/config.toml`:

```toml
gpsd_host = "localhost"
gpsd_port = 2947
min_distance_m = 15
max_interval_s = 60
data_path = "~/.local/share/gpslog/log.db"
```

All optional. Env overrides for the common ones:

- `GPSLOG_DATA_DIR` → overrides `data_path` (appends `log.db`).
- `GPSLOG_GPSD_HOST`, `GPSLOG_GPSD_PORT`.

## Tests

- `test_haversine.py` — distance between known coordinates
  (Saigon ↔ Hanoi ≈ 1160 km), symmetry, zero-distance.
- `test_time.py` — parse/format round-trip, UTC enforcement,
  malformed inputs.
- `test_store.py` — schema applied, append idempotent on
  duplicate ts+coords (spec: dupes allowed, so just verify
  count), range queries honor `since`/`until`, `near` bounding
  box + Haversine sanity.
- `test_daemon.py` — downsample rules (distance trigger, time
  trigger, placeholder drop, mode-<2 drop), injected TPV stream
  produces expected store rows.
- `test_gpsd_client.py` — handshake bytes correct, newline
  framing, malformed JSON skipped, close on EOF.
- `test_mcp_server.py` — handshake + `tools/list` shape + each
  `tools/call` round-trip against an in-memory store with
  seeded fixes; unknown method → -32601; tool exception →
  isError true.
- `test_mcp_server_loopback.py` — spawn `gpslog-mcp` as a
  subprocess against a temp DB, drive it with newline JSON,
  read newline JSON back.

Target: ~30 tests, all unit/integration, none hardware.

## Invariants

- Stdout is sacred in the MCP server. Logs to stderr.
- Daemon never crashes on gpsd disconnect — it reconnects with
  exponential backoff capped at 30 s.
- `(0, 0)` and `mode < 2` TPVs are dropped.
- Config failures (missing file, malformed TOML) fall back to
  defaults. Invalid numeric fields log a warning and use the
  default for that field.
- No threads in the daemon for v0. One socket reader + one
  SQLite connection. SQLite in WAL mode so the MCP server can
  read concurrently.
- MCP server opens the DB read-only.

## Ship list

1. [x] CONTRACT.
2. [ ] `haversine.py` + tests.
3. [ ] `_time.py` + tests.
4. [ ] `store.py` + schema + tests.
5. [ ] `config.py` + tests.
6. [ ] `gpsd_client.py` + tests.
7. [ ] `daemon.py` (downsample loop) + tests.
8. [ ] `mcp/tools.py` + tests.
9. [ ] `mcp/server.py` + loopback test.
10. [ ] `systemd/gpslog.service` user-level unit.
11. [ ] `make test` / `make lint` / `make typecheck` green.
12. [ ] Live smoke on Surface (gpsd + puck paired):
    - `gpspipe -w -n 3` shows a TPV with a fix.
    - `gpslog` logs incoming fixes to the DB; journalctl shows
      one "logged fix" line every 60 s while stationary.
    - `gpslog-mcp` handshake + `location.current` returns the
      most recent fix.
    - `location.at` with a recent ts returns the matching row.
13. [ ] Commit + tag `v0.1`.

## Deferred

- Retention / compaction job (rotate rows older than N days).
- Altitude / speed / heading columns. TPV carries them; we just
  don't store them yet.
- BLE-direct source (skip gpsd for pucks that emit plain NMEA
  over RFCOMM).
- `location.geocode(lat, lon)` with a Nominatim cache. Fits here
  better than in magicnote.
- `location.places` — user-named anchor points
  ("home", "work") so `location.visits(place="home")` works.
- Encryption at rest.
- Export (GPX / KML) tools.
- Web UI / map view (consumers own this).
