"""Subprocess loopback test — spawn gpslog-mcp, speak JSON-RPC to it.

Same shape as magicnotesurface's loopback test for its own MCP
server. Ensures the console entry point actually wires up.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from gpslog.store import Fix, append_fix, open_db

pytestmark = pytest.mark.integration


def _prime_db(tmp_path: Path) -> Path:
    db = tmp_path / "log.db"
    c = open_db(db)
    append_fix(c, Fix(
        ts="2026-04-18T00:00:00.000Z", lat=10.0, lon=106.0,
        accuracy_m=5.0, source="gpsd",
    ))
    c.close()
    return db


def test_module_entrypoint_answers_initialize(tmp_path: Path) -> None:
    db = _prime_db(tmp_path)
    env = os.environ.copy()
    env["GPSLOG_DATA_DIR"] = str(tmp_path)
    proc = subprocess.Popen(
        [sys.executable, "-m", "gpslog.mcp", "--data-path", str(db)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write('{"jsonrpc":"2.0","id":1,"method":"initialize"}\n')
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line, "no response from gpslog-mcp"
        resp = json.loads(line)
        assert resp["id"] == 1
        assert resp["result"]["serverInfo"]["name"] == "gpslog"

        proc.stdin.write(
            '{"jsonrpc":"2.0","id":2,"method":"tools/call",'
            '"params":{"name":"location.at","arguments":'
            '{"ts":"2026-04-18T00:00:00.000Z","max_age_s":300}}}\n'
        )
        proc.stdin.flush()
        line = proc.stdout.readline()
        resp = json.loads(line)
        assert resp["id"] == 2
        payload = json.loads(resp["result"]["content"][0]["text"])
        assert payload["lat"] == 10.0
    finally:
        proc.stdin.close() if proc.stdin else None
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
