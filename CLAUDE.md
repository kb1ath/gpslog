# gpslog — local GPS logger + MCP server

Session-start guide. Longer design detail lives in `CONTRACT.md`.
Prerequisites + host setup (BT GPS pairing, `gpsd` config) live
in `README.md`. When the docs disagree with this file, they win.

## What this is

A **background daemon** that subscribes to `gpsd` on the
loopback, downsamples fixes, and appends them to a local SQLite
log. Ships with an **MCP stdio server** (`gpslog-mcp`) that
exposes the log as tools — `location.at`, `location.current`,
`location.near`, `location.visits`, `location.timeline`. Any
local MCP client dials it; `magicnotesurface` is the first
consumer.

No network traffic. No cloud sync. The log is a plain SQLite
file at `~/.local/share/gpslog/log.db` (override with
`XDG_DATA_HOME` or `GPSLOG_DATA_DIR`).

## Package layout

| Module | Layer | Role |
|---|---|---|
| `gpslog.store` | 0 | SQLite schema + insert/query. Pure. |
| `gpslog.haversine` | 0 | Great-circle distance. Pure. |
| `gpslog._time` | 0 | ISO-8601 helpers. Pure. |
| `gpslog.config` | 0 | TOML config + env overrides. |
| `gpslog.gpsd_client` | 1 | TCP JSON reader on :2947. |
| `gpslog.daemon` | 1 | Downsample + forward gpsd fixes to store. |
| `gpslog.mcp.server` | 1 | JSON-RPC stdio MCP server. |
| `gpslog.mcp.tools` | 1 | Tool implementations (thin over `store`). |

**No UI.** No GTK imports. No threads where a plain blocking
loop will do — the daemon is a single-threaded `select`-style
reader that writes to SQLite synchronously.

## Running

```bash
make bootstrap          # venv + editable install
. .venv/bin/activate

make test               # unit + integration
make lint
make typecheck

make run                # start the daemon (foreground)
make run-mcp            # start the MCP server over stdio
```

For the daemon to do anything, `gpsd` must be running and
configured for your GPS source. See `README.md` for the BT
puck walkthrough.

## Consumers

- `magicnotesurface` — puts a line in its `mcp.toml`:
  ```toml
  [[servers]]
  name = "gpslog"
  transport = "stdio"
  command = "gpslog-mcp"
  ```
  Its `NOTEBOOK` spell allowlists `location.*` and calls
  `location.at(...)` for "where was I at X" questions.

Any stdio-capable MCP client works — Claude Desktop, custom
agents, shell scripts piping JSON-RPC by hand.

## Invariants

- Stdout is reserved for JSON-RPC when running as the MCP
  server. **All logging goes to stderr.** (Same discipline as
  magicnotesurface's MCP server — `logging.basicConfig(stream=
  sys.stderr)`.)
- The daemon never blocks on network. If `gpsd` disappears it
  reconnects with backoff.
- A fix with `lat == 0 and lon == 0` is treated as a
  placeholder and dropped (gpsd sometimes emits one before a
  real lock).
- All timestamps are ISO-8601 UTC (`Z` suffix). No localization
  in storage.
- Schema is append-only. Compaction is a separate retention
  job, not an ingest-time rewrite.
- Config values have safe defaults. Missing config file → use
  defaults. Never crash the daemon on bad config.

## Per-session ritual

This repo is small enough that the magicnotesurface session-TNN
ritual is overkill. One `CONTRACT.md` is the source of truth
until the project grows beyond a single daemon + MCP server.
For significant expansions (retention job, new tool families,
BLE-direct source bypassing gpsd), spin up a `sessions/NN-*/`
dir like magicnotesurface does.

## Not goals

- Mobile / phone logging (different hardware, different power
  constraints).
- Cloud sync.
- Encryption at rest. The DB is chmod 0600 under
  `~/.local/share`. If someone has filesystem access they have
  your data regardless.
- Map rendering. `location.visits` returns structured data;
  consumers draw their own maps.
