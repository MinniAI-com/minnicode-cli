"""`minnicode mcp list [--json]`: MinniCode's MCP servers for this
folder, for a person, a script, Claude Code or MinniMemoryMCP. It reads the config files only:
nothing is started, no key is needed, and env and header values are never printed, only their
names. An argument that looks like a credential is hidden."""

import argparse
import json
import os

from minni_code.mcp.external import shown_args, shown_url
from minni_code.mcp.servers import load_specs


def _row(spec) -> dict:
    return {
        "name": spec.name,
        "source": spec.source,
        "kind": spec.kind,
        "command": spec.command,
        "args": shown_args(spec.args),
        "url": shown_url(spec.url) if spec.url else "",
        "description": spec.description,
        "env": sorted(spec.env),
        "headers": sorted(spec.headers),
        "trusted": spec.trusted,
    }


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(prog="minnicode mcp", description="MinniCode's MCP servers")
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="the servers configured for this folder")
    listing.add_argument("--json", action="store_true", help="print JSON")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    specs, notes = load_specs(os.getcwd())
    rows = [_row(s) for s in specs]
    if args.json:
        print(json.dumps({"servers": rows, "notes": notes}, indent=2))
        return 0
    if not rows:
        print("No MCP servers are configured.")
    for row in rows:
        target = row["url"] or " ".join([row["command"], *row["args"]])
        trust = "" if row["trusted"] else " (not trusted)"
        print(f"{row['name']}  {row['source']} {row['kind']}{trust}  {target}")
        if row["description"]:
            print(f"    {row['description']}")
    for note in notes:
        print(f"! {note}")
    return 0
