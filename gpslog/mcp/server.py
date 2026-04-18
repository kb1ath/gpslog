"""MCP stdio server for gpslog.

Mirror of ``magicnotelinux.mcp.server`` in shape:

- JSON-RPC 2.0, newline-delimited, over stdin/stdout.
- Methods: ``initialize``, ``tools/list``, ``tools/call``.
- Tool names stay in dotted canonical form.
- Tool exceptions become ``isError: true`` tool results so the
  calling LLM can recover instead of crashing.

**Stdout is reserved for JSON-RPC frames.** All logging goes to
stderr.
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from pathlib import Path
from typing import Any, TextIO

from gpslog.config import load as load_config
from gpslog.mcp.tools import ToolArgumentError, ToolSpec, build_tool_specs
from gpslog.store import open_db

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"


class GpsLogMcpServer:
    """Serve the gpslog read-only tools over JSON-RPC stdio."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        tool_specs: list[ToolSpec] | None = None,
        server_name: str = "gpslog",
        server_version: str = "0.1",
    ) -> None:
        self._conn = conn
        self._tools = {t.name: t for t in (tool_specs or build_tool_specs())}
        self._server_name = server_name
        self._server_version = server_version

    # -- Public surface -------------------------------------------------

    def handle_request(
        self, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Dispatch one parsed JSON-RPC request.

        Returns the response dict, or ``None`` for notifications
        (no ``id``).
        """
        rid = payload.get("id")
        is_notification = "id" not in payload
        method = payload.get("method")

        if not isinstance(method, str) or not method:
            if is_notification:
                return None
            return _error(rid, -32600, "invalid request: method missing")

        if is_notification:
            return None

        if method == "initialize":
            return _ok(rid, self._on_initialize())
        if method == "tools/list":
            return _ok(rid, self._on_tools_list())
        if method == "tools/call":
            params = payload.get("params") or {}
            if not isinstance(params, dict):
                params = {}
            return _ok(rid, self._on_tools_call(params))
        return _error(rid, -32601, f"unknown method: {method}")

    def serve(self, stdin: TextIO, stdout: TextIO) -> None:
        """Loop reading one JSON-RPC request per line, writing replies."""
        for raw in stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("dropping non-json line: %r", line[:200])
                continue
            if not isinstance(payload, dict):
                continue
            resp = self.handle_request(payload)
            if resp is None:
                continue
            try:
                stdout.write(json.dumps(resp) + "\n")
                stdout.flush()
            except BrokenPipeError:
                return

    # -- Method handlers ------------------------------------------------

    def _on_initialize(self) -> dict[str, Any]:
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {
                "name": self._server_name,
                "version": self._server_version,
            },
        }

    def _on_tools_list(self) -> dict[str, Any]:
        return {
            "tools": [
                {
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": t.input_schema,
                }
                for t in self._tools.values()
            ]
        }

    def _on_tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _tool_error("missing 'name' in tools/call params")
        spec = self._tools.get(name)
        if spec is None:
            return _tool_error(f"unknown tool: {name}")
        args_raw = params.get("arguments") or {}
        args = args_raw if isinstance(args_raw, dict) else {}
        try:
            result = spec.handler(self._conn, args)
        except ToolArgumentError as exc:
            return _tool_error(str(exc))
        except Exception as exc:
            logger.exception("tool %s raised", name)
            return _tool_error(str(exc) or type(exc).__name__)
        text = json.dumps(result, separators=(",", ":"), default=str)
        return {"content": [{"type": "text", "text": text}], "isError": False}


# -- JSON-RPC helpers ---------------------------------------------------


def _ok(rid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": rid,
        "error": {"code": code, "message": message},
    }


def _tool_error(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


# -- CLI entry ----------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gpslog-mcp",
        description="MCP stdio server exposing gpslog's location.* tools.",
    )
    parser.add_argument(
        "--data-path",
        type=Path,
        default=None,
        help="Override config.toml / XDG_DATA_HOME default.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="%(asctime)s %(name)s %(levelname)s: %(message)s",
    )

    config = load_config()
    db_path = args.data_path if args.data_path is not None else config.data_path

    # Open read-only so the daemon (writer) and server (reader)
    # can share the file via WAL without stepping on each other.
    conn = open_db(db_path, read_only=True)
    try:
        server = GpsLogMcpServer(conn)
        logger.info(
            "gpslog-mcp ready — %d tools, data=%s",
            len(server._tools),
            db_path,
        )
        server.serve(sys.stdin, sys.stdout)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
