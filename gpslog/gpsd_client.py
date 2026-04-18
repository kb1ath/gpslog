"""TCP JSON client for gpsd. Layer 1.

`gpsd` listens on ``localhost:2947`` and speaks newline-delimited
JSON. On connect we send ``?WATCH={"enable":true,"json":true};``
and read TPV (time-position-velocity) messages. Everything else
(VERSION, DEVICES, WATCH, SKY) is ignored for v0.

The client is a generator. Consumers iterate :func:`stream_tpv`
and get back normalized dicts; reconnection + backoff is the
caller's concern (see :mod:`gpslog.daemon`).
"""

from __future__ import annotations

import json
import logging
import socket
from collections.abc import Iterator
from typing import Any, Protocol

logger = logging.getLogger(__name__)

WATCH_CMD = b'?WATCH={"enable":true,"json":true};\n'
CONNECT_TIMEOUT_S = 5.0


class LineReader(Protocol):
    """Minimal shape we need from a socket's file-like wrapper."""

    def readline(self) -> bytes: ...
    def close(self) -> None: ...


class LineWriter(Protocol):
    def write(self, data: bytes) -> int: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...


def connect(
    host: str, port: int, *, timeout_s: float = CONNECT_TIMEOUT_S
) -> tuple[LineReader, LineWriter]:
    """Open a TCP socket to gpsd, return `(reader, writer)` file objects."""
    sock = socket.create_connection((host, port), timeout=timeout_s)
    sock.settimeout(None)
    reader = sock.makefile("rb")
    writer = sock.makefile("wb")
    return reader, writer


def handshake(writer: LineWriter) -> None:
    """Send the `?WATCH` command — must be called before reading."""
    writer.write(WATCH_CMD)
    writer.flush()


def stream_tpv(reader: LineReader) -> Iterator[dict[str, Any]]:
    """Yield normalized TPV dicts from a gpsd newline-JSON stream.

    Each dict has keys: ``ts`` (ISO-8601 str or None), ``lat``,
    ``lon`` (floats or None), ``accuracy_m`` (float or None),
    ``mode`` (int, 0/1/2/3). Non-TPV messages are skipped.
    Malformed JSON lines are logged and skipped; they do not
    abort the stream.
    """
    while True:
        line = reader.readline()
        if not line:
            return  # EOF — caller reconnects
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.debug("skipping malformed gpsd line: %s", exc)
            continue
        if not isinstance(msg, dict):
            continue
        if msg.get("class") != "TPV":
            continue
        yield _normalize_tpv(msg)


def _normalize_tpv(msg: dict[str, Any]) -> dict[str, Any]:
    ts = msg.get("time")
    lat = _float_or_none(msg.get("lat"))
    lon = _float_or_none(msg.get("lon"))
    accuracy = _accuracy_m(msg)
    mode = msg.get("mode", 0)
    if not isinstance(mode, int):
        mode = 0
    return {
        "ts": ts if isinstance(ts, str) else None,
        "lat": lat,
        "lon": lon,
        "accuracy_m": accuracy,
        "mode": mode,
    }


def _accuracy_m(msg: dict[str, Any]) -> float | None:
    epx = _float_or_none(msg.get("epx"))
    epy = _float_or_none(msg.get("epy"))
    if epx is None and epy is None:
        return None
    if epx is None:
        return epy
    if epy is None:
        return epx
    return max(epx, epy)


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None
