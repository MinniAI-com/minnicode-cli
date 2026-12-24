"""/mcp says what is wrong in plain words (`/mcp add notion` in Desktop's chat used to print
every form of the command instead of saying what could not be found). Each mistake
gets one line on what is wrong and the next step; every form is shown only when asked for.
Everything runs in conftest's temp home, with the other tools' files written there."""

import io
import json
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import MCP_ADD_FORMS, MCP_FORMS, SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import external
from minni_code.mcp import session as mcp_session
from minni_code.safety import AutoApprove
from tests.cases import each_case

NOTION = {"command": "npx", "args": ["-y", "@notionhq/notion-mcp-server"]}
OTHER = {"command": "uvx", "args": ["notion-mcp"]}
PG = {"command": "pg-mcp", "args": ["--read-only"]}


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


def _state(root):
    buf = io.StringIO()
    state = SessionState(
        console=Console(file=buf, force_terminal=False, width=1000),
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _setup(root: Path, setup: dict) -> None:
    home = Path(external.HOME)
    _write(config_module.USER_CONFIG_PATH, {"mcp_servers": setup.get("mine", {})})
    if "cursor" in setup:
        _write(home / ".cursor" / "mcp.json", {"mcpServers": setup["cursor"]})
    if "claude" in setup:
        _write(Path(external.CLAUDE_USER_CONFIG), {"mcpServers": setup["claude"]})
    if "project" in setup:
        _write(root / ".minnicode.json", {"mcp_servers": setup["project"]})
    if "repo" in setup:
        _write(root / ".mcp.json", {"mcpServers": setup["repo"]})


def _case_message(tmp_path, line, setup, expected):
    _setup(tmp_path, setup)
    state, buf = _state(tmp_path)
    handle_command(line, state)
    out = buf.getvalue()
    assert f"Error: {expected}" in out, out
    assert "usage:" not in out
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["mcp_servers"] == setup.get("mine", {})


def test_each_mistake_says_what_is_wrong_and_the_next_step(tmp_path):
    each_case(
        _case_message,
        "line, setup, expected",
        [
            # /mcp add <name> with nothing after it, by what MinniCode knows of the name.
            (
                "/mcp add notion",
                {"mine": {"notion": NOTION}},
                "notion is already one of your MCP servers. Change its description with "
                '/mcp add notion --description "...", or remove it with /mcp remove notion.',
            ),
            (
                "/mcp add notion",
                {"cursor": {"notion": NOTION}},
                "notion is set up in Cursor. /mcp import notion copies it into MinniCode.",
            ),
            (
                "/mcp add notion",
                {"cursor": {"Notion": NOTION}, "claude": {"notion": NOTION}},
                "notion is set up in Claude Code and Cursor. /mcp import notion copies it into "
                "MinniCode.",
            ),
            (
                "/mcp add notion",
                {"cursor": {"notion": NOTION}, "claude": {"notion": OTHER}},
                "notion is set up in Claude Code and Cursor, as different servers. /mcp import "
                "claude-code:notion or cursor:notion copies one into MinniCode.",
            ),
            (
                "/mcp add notion",
                {"mine": {"docs": NOTION}, "cursor": {"notion": NOTION}},
                "MinniCode already has this server, as docs. /mcp lists it.",
            ),
            (
                "/mcp add notion",
                {"project": {"notion": NOTION}},
                "notion is this project's MCP server, from its .minnicode.json. /trust lets it "
                "run; to add one of your own, choose another name.",
            ),
            (
                "/mcp add notion",
                {"repo": {"notion": NOTION}},
                "notion is in this repo's .mcp.json, which MinniCode never copies. Add it by "
                "saying what to run: /mcp add notion <command> or /mcp add notion --url "
                "<https url>.",
            ),
            (
                "/mcp add notion",
                {},
                "MinniCode doesn't know a server called notion: only github and minnimemory "
                "have a built-in setup.\nAdd it by saying what to run: /mcp add notion <command> "
                "or /mcp add notion --url <https url>. Notion's MCP docs give the command or "
                "address.",
            ),
            (
                '/mcp add notion --description "pages"',
                {},
                "MinniCode doesn't know a server called notion",
            ),
            (
                "/mcp add notion --env NOTION_TOKEN",
                {},
                "MinniCode doesn't know a server called notion",
            ),
            # The other mistakes of /mcp add.
            (
                "/mcp add",
                {},
                "Name the server to add: /mcp add <name> <command>, or /mcp add <name> --url "
                "<https url>.",
            ),
            ("/mcp add notion --url", {}, "--url needs an https address after it."),
            (
                "/mcp add notion --url --oauth",
                {},
                "--url needs an https address after it.",
            ),
            (
                "/mcp add notion --env",
                {},
                "--env needs a variable name after it, e.g. --env NOTION_TOKEN.",
            ),
            (
                "/mcp add notion --description",
                {},
                "--description needs the text after it, in quotes.",
            ),
            (
                "/mcp add notion --foo npx",
                {},
                "/mcp add doesn't know --foo. It takes --env, --url, --oauth and --description.",
            ),
            (
                "/mcp add notion --url https://mcp.notion.com/mcp npx notion-mcp",
                {},
                "Give a command or --url, not both.",
            ),
            (
                "/mcp add notion --oauth npx notion-mcp",
                {},
                "--oauth is for a server at a URL: add --url <https url>.",
            ),
            (
                "/mcp add notion --oauth",
                {},
                "--oauth is for a server at a URL: add --url <https url>.",
            ),
            (
                "/mcp add Notion_Work npx notion-mcp",
                {},
                "Server names are lowercase letters, digits and dashes, up to 32: try "
                "notion-work.",
            ),
            (
                "/mcp add --url https://mcp.notion.com/mcp",
                {},
                "Put the server's name first: /mcp add <name> <command>, or /mcp add <name> "
                "--url <https url>.",
            ),
            (
                '/mcp add notion --description "pages',
                {},
                "/mcp add could not read that: no closing quotation.",
            ),
            # The other subcommands.
            (
                "/mcp frobnicate",
                {},
                "/mcp doesn't know frobnicate. It takes add, import, remove, start, stop, "
                "tools, login and logout; /mcp alone lists your servers.",
            ),
            (
                "/mcp start",
                {"mine": {"pg": PG}},
                "Name the server to start: /mcp start <server>. MinniCode has: pg.",
            ),
            (
                "/mcp tools",
                {},
                "Name the server to list the tools of: /mcp tools <server>. MinniCode has no "
                "MCP servers yet: /mcp add <name> <command> adds one.",
            ),
            (
                "/mcp stop nope",
                {"mine": {"pg": PG, "docs": NOTION}},
                "MinniCode has no MCP server called nope. MinniCode has: docs, pg.",
            ),
            (
                "/mcp remove nope",
                {},
                "MinniCode has no MCP server called nope, and none at all yet: /mcp add <name> "
                "<command> adds one.",
            ),
            (
                "/mcp login nope",
                {"mine": {"pg": PG}},
                "MinniCode has no MCP server called nope. MinniCode has: pg.",
            ),
            (
                "/mcp login github",
                {},
                "GitHub is not set up yet: /mcp add github sets it up.",
            ),
            (
                "/mcp logout pg",
                {"mine": {"pg": PG}},
                "pg does not sign in through the browser, so there is nothing to sign out of: "
                "only a server added with --oauth does.",
            ),
            (
                "/mcp import",
                {},
                "Name the server to import: /mcp import <name>. MinniCode found no MCP servers "
                "in them.",
            ),
            (
                "/mcp import nope",
                {"cursor": {"pg": PG}},
                "None of your other AI tools has a server called nope. They have: pg.",
            ),
        ],
        tmp_path=tmp_path,
        autouse=("fresh_session",),
    )


def _case_forms_on_request(tmp_path, line, forms):
    _setup(tmp_path, {})
    state, buf = _state(tmp_path)
    handle_command(line, state)
    out = buf.getvalue()
    assert forms.splitlines()[0] in out and "Error" not in out


def test_every_form_is_shown_only_when_asked_for(tmp_path):
    each_case(
        _case_forms_on_request,
        "line, forms",
        [
            ("/mcp add --help", MCP_ADD_FORMS),
            ("/mcp add notion --help", MCP_ADD_FORMS),
            ("/mcp --help", MCP_FORMS),
            ("/mcp help", MCP_FORMS),
        ],
        tmp_path=tmp_path,
        autouse=("fresh_session",),
    )


def test_a_flag_after_the_command_is_the_commands_own(tmp_path):
    _setup(tmp_path, {})
    state, buf = _state(tmp_path)
    handle_command("/mcp add notion npx -y notion-mcp --help", state)
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["mcp_servers"]["notion"]["args"] == ["-y", "notion-mcp", "--help"]
    assert "Added notion." in buf.getvalue()
