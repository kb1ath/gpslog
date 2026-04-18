# gpslog

Local background GPS logger + MCP server. Reads `gpsd`, logs
downsampled fixes to SQLite, answers where-was-I-at-X questions
over stdio MCP.

No network traffic. No cloud. Data lives in
`~/.local/share/gpslog/log.db`.

## Install

```bash
cd ~/LLM_PROJECTS/gpslog
make bootstrap
. .venv/bin/activate
```

This puts two console scripts on the path:

- `gpslog` — the daemon (reads gpsd → writes SQLite).
- `gpslog-mcp` — the MCP stdio server.

## Host prerequisites — getting `gpsd` to see your BT GPS

Ubuntu 24.04 with a Bluetooth GPS puck:

```bash
sudo apt install gpsd gpsd-clients bluez
```

1. **Pair the puck** (once):
   ```bash
   bluetoothctl
   [bluetooth]# scan on
   [bluetooth]# pair AA:BB:CC:DD:EE:FF
   [bluetooth]# trust AA:BB:CC:DD:EE:FF
   [bluetooth]# connect AA:BB:CC:DD:EE:FF
   ```

2. **Bind RFCOMM** (maps the BT serial port to `/dev/rfcomm0`).
   Most pucks use channel 1. Put this in
   `/etc/systemd/system/rfcomm0.service` so it survives reboot:

   ```ini
   [Unit]
   Description=RFCOMM BT-GPS
   After=bluetooth.service
   Requires=bluetooth.service

   [Service]
   ExecStart=/usr/bin/rfcomm bind /dev/rfcomm0 AA:BB:CC:DD:EE:FF 1
   ExecStop=/usr/bin/rfcomm release /dev/rfcomm0
   Type=oneshot
   RemainAfterExit=yes

   [Install]
   WantedBy=multi-user.target
   ```

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now rfcomm0
   ```

3. **Point `gpsd` at the serial node.** Edit `/etc/default/gpsd`:

   ```
   DEVICES="/dev/rfcomm0"
   GPSD_OPTIONS="-n"         # start without waiting for a client
   START_DAEMON="true"
   ```

   ```bash
   sudo systemctl restart gpsd
   ```

4. **Verify.** With the puck pointed at the sky:

   ```bash
   gpspipe -w -n 5          # 5 JSON messages; TPV means a fix
   cgps                     # ncurses satellite view
   ```

   A TPV message with `mode >= 2` means gpsd has a 2D or 3D
   fix and `gpslog` can start logging.

## Run the daemon

```bash
gpslog                   # foreground, stderr logs
```

Or install as a systemd **user** service:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/gpslog.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gpslog
journalctl --user -u gpslog -f
```

## Query via MCP

Any MCP stdio client works. From magicnotesurface, add to
`~/.config/magicnotesurface/mcp.toml`:

```toml
[[servers]]
name = "gpslog"
transport = "stdio"
command = "gpslog-mcp"
args = []
```

### Tools

| Name | Args | Returns |
|---|---|---|
| `location.current` | `max_age_s=300` | most recent fix, or `null` if older than `max_age_s` |
| `location.at` | `ts` (ISO-8601), `max_age_s=600` | fix nearest that time within the tolerance, or `null` |
| `location.near` | `lat`, `lon`, `radius_m`, `since?`, `until?`, `limit=1000` | fixes within the radius |
| `location.visits` | `lat`, `lon`, `radius_m`, `min_duration_s=300`, `since?`, `until?` | enter/leave pairs of contiguous in-radius time |
| `location.timeline` | `start`, `end`, `downsample_s=60` | fixes between start+end, ≤1 per bucket |

All fix objects: `{ts, lat, lon, accuracy_m, source}`.

## Config

`~/.config/gpslog/config.toml` (all optional):

```toml
gpsd_host = "localhost"
gpsd_port = 2947
min_distance_m = 15          # log only if moved > this
max_interval_s = 60          # or if last log was this long ago
data_path = "~/.local/share/gpslog/log.db"
```

Env overrides: `GPSLOG_DATA_DIR`, `GPSLOG_GPSD_HOST`,
`GPSLOG_GPSD_PORT`.

## Development

```bash
make test       # unit + integration (< 1s)
make lint
make typecheck
```

Tests don't require `gpsd` or the puck — the gpsd reader takes
an injected stream of TPV dicts.
