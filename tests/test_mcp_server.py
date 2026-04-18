"""Unit + integration tests for gpslog.mcp.server."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from gpslog.mcp.server import GpsLogMcpServer
from gpslog.store import Fix, append_fix, open_db

pytestmark = pytest.mark.integration


@pytest.fixture()
def conn(tmp_path: Path):
    db = tmp_path / "log.db"
    c = open_db(db)
    append_fix(c, Fix(
        ts="2026-04-18T00:00:00.000Z", lat=10.0, lon=106.0,
        accuracy_m=5.0, source="gpsd",
    ))
    yield c
    c.close()


def test_initialize_returns_handshake(conn) -> None:
    server = GpsLogMcpServer(conn)
    resp = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert resp is not None
    assert resp["id"] == 1
    assert resp["result"]["protocolVersion"] == "2024-11-05"
    assert resp["result"]["serverInfo"]["name"] == "gpslog"


def test_tools_list_returns_five(conn) -> None:
    server = GpsLogMcpServer(conn)
    resp = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert resp is not None
    names = {t["name"] for t in resp["result"]["tools"]}
    assert names == {
        "location.current", "location.at", "location.near",
        "location.visits", "location.timeline",
    }


def test_tools_call_happy_path(conn) -> None:
    server = GpsLogMcpServer(conn)
    resp = server.handle_request({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "location.at", "arguments": {
            "ts": "2026-04-18T00:00:00.000Z", "max_age_s": 300,
        }},
    })
    assert resp is not None
    assert resp["result"]["isError"] is False
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["lat"] == 10.0


def test_tools_call_bad_arg_returns_iserror(conn) -> None:
    server = GpsLogMcpServer(conn)
    resp = server.handle_request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "location.at", "arguments": {"ts": "not-a-date"}},
    })
    assert resp is not None
    assert resp["result"]["isError"] is True


def test_unknown_method_returns_minus_32601(conn) -> None:
    server = GpsLogMcpServer(conn)
    resp = server.handle_request({"jsonrpc": "2.0", "id": 5, "method": "unknown"})
    assert resp is not None
    assert resp["error"]["code"] == -32601


def test_notification_no_reply(conn) -> None:
    server = GpsLogMcpServer(conn)
    # No 'id' means notification.
    resp = server.handle_request(
        {"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert resp is None


def test_unknown_tool_returns_iserror(conn) -> None:
    server = GpsLogMcpServer(conn)
    resp = server.handle_request({
        "jsonrpc": "2.0", "id": 6, "method": "tools/call",
        "params": {"name": "location.does_not_exist", "arguments": {}},
    })
    assert resp is not None
    assert resp["result"]["isError"] is True


def test_serve_round_trip(conn) -> None:
    server = GpsLogMcpServer(conn)
    stdin = io.StringIO(
        '{"jsonrpc":"2.0","id":1,"method":"initialize"}\n'
        '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    )
    stdout = io.StringIO()
    server.serve(stdin, stdout)
    lines = [ln for ln in stdout.getvalue().splitlines() if ln]
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["id"] == 1
    second = json.loads(lines[1])
    assert second["id"] == 2


def test_malformed_json_line_skipped(conn) -> None:
    server = GpsLogMcpServer(conn)
    stdin = io.StringIO(
        "not-json-line\n"
        '{"jsonrpc":"2.0","id":1,"method":"initialize"}\n'
    )
    stdout = io.StringIO()
    server.serve(stdin, stdout)
    lines = [ln for ln in stdout.getvalue().splitlines() if ln]
    assert len(lines) == 1
