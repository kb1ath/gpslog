"""Unit tests for gpslog.gpsd_client."""

from __future__ import annotations

import io
import json

import pytest

from gpslog.gpsd_client import WATCH_CMD, handshake, stream_tpv

pytestmark = pytest.mark.unit

TS0 = "2026-04-18T00:00:00.000Z"
TS1 = "2026-04-18T00:01:00.000Z"


class _Writer:
    def __init__(self) -> None:
        self.buf = io.BytesIO()

    def write(self, data: bytes) -> int:
        return self.buf.write(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


class _Reader:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)

    def readline(self) -> bytes:
        if not self._lines:
            return b""
        return self._lines.pop(0)

    def close(self) -> None:
        pass


def _tpv_line(**fields: object) -> bytes:
    base: dict[str, object] = {"class": "TPV"}
    base.update(fields)
    return (json.dumps(base) + "\n").encode("utf-8")


def test_handshake_sends_watch_command() -> None:
    w = _Writer()
    handshake(w)
    assert w.buf.getvalue() == WATCH_CMD


def test_stream_yields_tpv_only() -> None:
    reader = _Reader([
        (json.dumps({"class": "VERSION", "release": "3.22"}) + "\n").encode(),
        _tpv_line(mode=3, lat=10.0, lon=106.0, epx=5.0, epy=5.0, time=TS0),
        (json.dumps({"class": "SKY"}) + "\n").encode(),
        _tpv_line(mode=2, lat=11.0, lon=107.0, time=TS1),
    ])
    msgs = list(stream_tpv(reader))
    assert len(msgs) == 2
    assert msgs[0]["lat"] == 10.0
    assert msgs[0]["accuracy_m"] == 5.0
    assert msgs[1]["accuracy_m"] is None
    assert msgs[1]["mode"] == 2


def test_stream_skips_malformed_json_then_continues() -> None:
    reader = _Reader([
        b"not json\n",
        _tpv_line(mode=3, lat=10.0, lon=106.0, time=TS0),
    ])
    msgs = list(stream_tpv(reader))
    assert len(msgs) == 1
    assert msgs[0]["lat"] == 10.0


def test_stream_ends_on_eof() -> None:
    reader = _Reader([])
    assert list(stream_tpv(reader)) == []


def test_accuracy_uses_max_of_epx_epy() -> None:
    reader = _Reader([
        _tpv_line(mode=3, lat=10.0, lon=106.0, epx=3.0, epy=8.0, time=TS0),
    ])
    msg = next(stream_tpv(reader))
    assert msg["accuracy_m"] == 8.0


def test_non_numeric_lat_becomes_none() -> None:
    reader = _Reader([
        _tpv_line(mode=3, lat="not a number", lon=106.0, time=TS0),
    ])
    msg = next(stream_tpv(reader))
    assert msg["lat"] is None


def test_non_dict_line_skipped() -> None:
    reader = _Reader([
        b'[1, 2, 3]\n',
        _tpv_line(mode=3, lat=10.0, lon=106.0, time=TS0),
    ])
    msgs = list(stream_tpv(reader))
    assert len(msgs) == 1
