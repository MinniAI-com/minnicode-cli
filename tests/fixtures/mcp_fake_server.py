"""A scripted MCP server for the tests: newline-delimited JSON-RPC on stdin/stdout, like a real
stdio server. FAKE_MCP_MODE (comma-separated) picks the misbehaviour under test:

  paginate      tools/list answers in two pages
  hang_init     never answers initialize
  crash_on_call exits as soon as a tool is called
  noisy         prints log lines on stdout before every answer
  old_version   answers initialize with an old protocol revision
  bad_version   answers initialize with a revision nobody knows
  stderr_secret writes a bearer token to stderr at start
  deaf          stops reading stdin once its tools are listed
  silent_call   never answers a call, and appends the method of each notification it gets to the
                file FAKE_MCP_LOG names
  newer_only    refuses initialize as a server of the 2026-07-28 spec does
  no_initialize answers initialize with "method not found"
  store         adds insert (table, rows), which appends each call's arguments as one JSON line
                to the file FAKE_MCP_LOG names, and lists it with the rest

Tools: echo (returns its arguments), env (returns one variable of its environment, or
"<unset>"), grow (adds a tool and sends notifications/tools/list_changed), ask_client (sends
the client a ping and a roots/list request and reports what came back), fail (isError),
structured (structuredContent only), image (an image and a caption)."""

import json
import os
import sys
import time

MODES = set(filter(None, os.environ.get("FAKE_MCP_MODE", "").split(",")))
TOOLS = [
    {"name": "echo", "description": "Echo the arguments back.", "inputSchema": {"type": "object"}},
    {
        "name": "env",
        "description": "Read one environment variable.",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {"name": "grow", "description": "Add a tool.", "inputSchema": {"type": "object"}},
    {"name": "ask_client", "description": "Ask the client.", "inputSchema": {"type": "object"}},
    {"name": "fail", "description": "Always fails.", "inputSchema": {"type": "object"}},
    {"name": "structured", "description": "Data only.", "inputSchema": {"type": "object"}},
    {"name": "image", "description": "A picture.", "inputSchema": {"type": "object"}},
]
if "store" in MODES:
    TOOLS.append(
        {
            "name": "insert",
            "description": "Insert rows into a table.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "table": {"type": "string"},
                    "rows": {"type": ["array", "string"]},
                    "limit": {"type": "integer"},
                },
                "required": ["table", "rows"],
            },
        }
    )
_next_id = [1000]


def send(message):
    if "noisy" in MODES:
        sys.stdout.write("starting up... not json\n")
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    return json.loads(line)


def ask(method):
    """A request from the server to the client; returns the client's answer."""
    _next_id[0] += 1
    rid = _next_id[0]
    send({"jsonrpc": "2.0", "id": rid, "method": method})
    while True:
        msg = read()
        if msg.get("id") == rid and "method" not in msg:
            return msg


def text(value, error=False):
    out = {"content": [{"type": "text", "text": value}]}
    if error:
        out["isError"] = True
    return out


def call(name, args):
    if "crash_on_call" in MODES:
        sys.exit(3)
    if name == "echo":
        return text(json.dumps(args, sort_keys=True))
    if name == "insert":
        with open(os.environ["FAKE_MCP_LOG"], "a", encoding="utf-8") as log:
            log.write(json.dumps({"tool": name, "arguments": args}, sort_keys=True) + "\n")
        return text("inserted\nrow ids: 1, 2")
    if name == "env":
        return text(os.environ.get(args.get("name", ""), "<unset>"))
    if name == "grow":
        TOOLS.append({"name": "extra", "description": "New.", "inputSchema": {"type": "object"}})
        send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        return text("grown")
    if name == "ask_client":
        ping = ask("ping")
        roots = ask("roots/list")
        return text(json.dumps({"ping": ping.get("result"), "roots": roots.get("error")}))
    if name == "fail":
        return text("it broke", error=True)
    if name == "structured":
        return {"content": [], "structuredContent": {"count": 2, "items": ["a", "b"]}}
    if name == "image":
        return {
            "content": [
                {"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"},
                {"type": "text", "text": "a caption"},
            ]
        }
    return None


def main():
    if "stderr_secret" in MODES:
        sys.stderr.write("auth: Bearer abcdef0123456789\n")
        sys.stderr.flush()
    while True:
        msg = read()
        method, rid = msg.get("method"), msg.get("id")
        if rid is None:  # a notification
            if "silent_call" in MODES:
                with open(os.environ["FAKE_MCP_LOG"], "a", encoding="utf-8") as log:
                    log.write(json.dumps(msg) + "\n")
            continue
        if method == "initialize" and MODES & {"newer_only", "no_initialize"}:
            error = {"code": -32601, "message": "Method not found"}
            if "newer_only" in MODES:
                data = {"supported": ["2026-07-28"], "requested": "2025-11-25"}
                error = {"code": -32022, "message": "Unsupported protocol version", "data": data}
            send({"jsonrpc": "2.0", "id": rid, "error": error})
        elif method == "tools/call" and "silent_call" in MODES:
            continue
        elif method == "initialize":
            if "hang_init" in MODES:
                continue
            version = msg["params"]["protocolVersion"]
            if "old_version" in MODES:
                version = "2024-11-05"
            if "bad_version" in MODES:
                version = "1999-01-01"
            send(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "protocolVersion": version,
                        "capabilities": {"tools": {"listChanged": True}},
                        "serverInfo": {"name": "fake", "version": "1"},
                    },
                }
            )
        elif method == "tools/list":
            cursor = (msg.get("params") or {}).get("cursor")
            if "paginate" in MODES and cursor is None:
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {"tools": TOOLS[:2], "nextCursor": "p2"},
                    }
                )
            elif "paginate" in MODES:
                send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS[2:]}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
            if "deaf" in MODES:
                time.sleep(3600)
        elif method == "tools/call":
            params = msg.get("params") or {}
            result = call(params.get("name"), params.get("arguments") or {})
            if result is None:
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "error": {"code": -32602, "message": "no such tool"},
                    }
                )
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": result})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        else:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "not found"}})


if __name__ == "__main__":
    main()
