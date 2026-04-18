"""Downsample + forward loop. Layer 1.

Reads TPV dicts from a gpsd stream, applies the downsampling
rules (drop placeholder, drop no-fix, log on distance-or-time
threshold), and appends accepted fixes to the store.

Exposes :func:`main` as the console entry point; the runtime
handles reconnection with exponential backoff so a puck that
drops in and out doesn't crash the service.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from gpslog._time import now_iso, parse_iso
from gpslog.config import Config
from gpslog.config import load as load_config
from gpslog.gpsd_client import connect, handshake, stream_tpv
from gpslog.haversine import haversine_m
from gpslog.store import Fix, append_fix, latest_fix, open_db

logger = logging.getLogger(__name__)

BACKOFF_INITIAL_S = 1.0
BACKOFF_MAX_S = 30.0


@dataclass
class DownsampleState:
    """In-memory last-logged fix; drives the thresholds."""

    last_fix: Fix | None = None


def should_log(
    *,
    tpv: dict[str, Any],
    state: DownsampleState,
    min_distance_m: float,
    max_interval_s: float,
) -> bool:
    """Apply the downsample rules. True → persist this TPV."""
    if tpv.get("mode", 0) < 2:
        return False
    lat = tpv.get("lat")
    lon = tpv.get("lon")
    if lat is None or lon is None:
        return False
    if lat == 0.0 and lon == 0.0:
        return False
    last = state.last_fix
    if last is None:
        return True
    distance = haversine_m(last.lat, last.lon, lat, lon)
    if distance >= min_distance_m:
        return True
    try:
        new_dt = parse_iso(tpv.get("ts") or now_iso())
        delta = (new_dt - parse_iso(last.ts)).total_seconds()
    except ValueError:
        return True
    return delta >= max_interval_s


def tpv_to_fix(tpv: dict[str, Any]) -> Fix:
    """Convert a normalized TPV dict to a Fix row."""
    ts = tpv.get("ts")
    if not isinstance(ts, str):
        ts = now_iso()
    lat = tpv["lat"]
    lon = tpv["lon"]
    accuracy = tpv.get("accuracy_m")
    return Fix(
        ts=ts,
        lat=float(lat),
        lon=float(lon),
        accuracy_m=(float(accuracy) if accuracy is not None else None),
        source="gpsd",
    )


def process_stream(
    *,
    stream: Iterable[dict[str, Any]],
    state: DownsampleState,
    conn: Any,
    min_distance_m: float,
    max_interval_s: float,
) -> int:
    """Drive the downsample + insert loop over a finite or infinite stream.

    Returns the number of fixes actually persisted. Useful for
    tests (bounded stream) and as the inner loop of the daemon
    (infinite stream).
    """
    logged = 0
    for tpv in stream:
        if not should_log(
            tpv=tpv,
            state=state,
            min_distance_m=min_distance_m,
            max_interval_s=max_interval_s,
        ):
            continue
        fix = tpv_to_fix(tpv)
        append_fix(conn, fix)
        state.last_fix = fix
        logged += 1
    return logged


def run_forever(
    config: Config,
    *,
    sleep: Callable[[float], None] = time.sleep,
    should_continue: Callable[[], bool] = lambda: True,
) -> int:
    """Connect → stream → reconnect-on-drop loop.

    Separate from :func:`main` so tests can inject fakes.
    Returns the total number of fixes logged across all
    connection attempts (mostly useful in tests — in production
    this runs until SIGINT).
    """
    conn = open_db(config.data_path)
    state = DownsampleState(last_fix=latest_fix(conn))
    logger.info(
        "daemon started, data_path=%s last_fix=%s",
        config.data_path,
        state.last_fix.ts if state.last_fix else None,
    )
    total = 0
    backoff = BACKOFF_INITIAL_S
    while should_continue():
        try:
            reader, writer = connect(config.gpsd_host, config.gpsd_port)
        except OSError as exc:
            logger.warning(
                "gpsd connect failed (%s); retry in %.1fs", exc, backoff
            )
            sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX_S)
            continue
        backoff = BACKOFF_INITIAL_S
        logger.info(
            "connected to gpsd at %s:%s", config.gpsd_host, config.gpsd_port
        )
        try:
            handshake(writer)
            logged = process_stream(
                stream=stream_tpv(reader),
                state=state,
                conn=conn,
                min_distance_m=config.min_distance_m,
                max_interval_s=config.max_interval_s,
            )
            total += logged
            logger.info(
                "gpsd stream ended; persisted %d fixes this session", logged
            )
        except OSError as exc:
            logger.warning("gpsd stream error: %s", exc)
        finally:
            reader.close()
            writer.close()
        if should_continue():
            sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX_S)
    conn.close()
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gpslog")
    parser.add_argument(
        "--once", action="store_true",
        help="exit after the first gpsd connection drops (tests / smoke)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    config = load_config()

    if args.once:
        run_forever(config, should_continue=_once_factory())
        return 0

    stopping = {"flag": False}

    def handle_stop(_signum: int, _frame: Any) -> None:
        logger.info("received stop signal; shutting down")
        stopping["flag"] = True

    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)
    run_forever(config, should_continue=lambda: not stopping["flag"])
    return 0


def _once_factory() -> Callable[[], bool]:
    calls = {"n": 0}

    def once() -> bool:
        calls["n"] += 1
        return calls["n"] <= 1

    return once
