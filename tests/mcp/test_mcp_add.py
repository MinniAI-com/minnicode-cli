"""MinniCode adds an MCP server itself: the model's mcp_add tool and the typed /mcp add <name>
forms. The entry is shown and needs a typed y every time, goes only to the user's config.json, names
env variables only as ${NAME}, and never overwrites a server."""

import io
import json
import sys
from pathlib import Path

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.mcp import session as mcp_session
from minni_code.mcp import tools as mcp_tools
from minni_code.memory import loader
from minni_code.safety import AutoApprove
from minni_code.tools.schemas import DANGER_CLASS, TOOL_SCHEMAS
from tests.cases import each_case

FAKE = str(Path(__file__).parent.parent / "fixtures" / "mcp_fake_server.py")


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


@pytest.fixture
def answers(monkeypatch):
    script: list = []
    asked: list = []

    def ask(console, prompt):
        asked.append(prompt)
        if not script:
            raise AssertionError(f"unexpected prompt: {prompt}")
        return script.pop(0)

    monkeypatch.setattr("minni_code.safety.ask", ask)
    return script, asked


def _cfg(root):
    return Config(provider="nvidia", model=None, root=str(root), test_command="pytest -q")


def _user_config(servers):
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": servers}), encoding="utf-8"
    )


def _saved():
    return json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))["mcp_servers"]


def _add(root, args, auto=None):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    out = mcp_tools.execute(console, _cfg(root), auto or AutoApprove(), "mcp_add", args, set())
    return out, buf.getvalue()


FAKE_ARGS = {"name": "fake", "command": sys.executable, "args": [FAKE], "description": "a fake"}


def test_mcp_add_is_always_offered_and_never_auto_approved():
    assert "mcp_add" in [t["function"]["name"] for t in TOOL_SCHEMAS]
    assert DANGER_CLASS["mcp_add"] == "risky"
    assert "mcp_add" in safety.NEVER_AUTO_TOOLS and "mcp_add" in safety.EXPLICIT_YES_TOOLS


def test_a_yes_saves_the_entry_and_the_new_server_is_usable(tmp_path, answers):
    _user_config({})
    script, asked = answers
    script += ["y"]
    out, shown = _add(tmp_path, FAKE_ARGS)
    assert out.startswith("Added MCP server fake") and "mcp_tools(fake)" in out
    assert _saved()["fake"] == {
        "command": sys.executable,
        "args": [FAKE],
        "description": "a fake",
    }
    assert "mcp_fake_server.py" in shown and "Add MCP(fake)" in shown
    assert "Added MCP server fake to your config." in shown
    assert "Do you want to add the MCP server fake?" in shown
    assert not (tmp_path / ".minnicode.json").exists()  # never the project's file
    names = [t["function"]["name"] for t in agent_mod.session_tool_schemas(_cfg(tmp_path))]
    assert names[-2:] == ["mcp_tools", "mcp_call"]
    assert "- fake: a fake" in loader.load_system_prompt(_cfg(tmp_path))
    script += ["y"]  # starting it asks, like any server
    listed = mcp_tools.execute(
        Console(file=io.StringIO()), _cfg(tmp_path), AutoApprove(), "mcp_tools",
        {"server": "fake"}, set(),
    )  # fmt: skip
    assert "MCP server fake" in asked[-1] or len(asked) == 2
    assert "echo" in listed


def test_no_saves_nothing_and_leaves_a_record(tmp_path, answers):
    _user_config({})
    answers[0].append("n")
    out, shown = _add(tmp_path, FAKE_ARGS)
    assert out == mcp_tools.DECLINED
    assert _saved() == {}
    assert "Add MCP(fake)" in shown and "Declined" in shown


# Auto mode (/auto) covers it: it asks only for a PR or a merge.
def _case_test_no_auto_approval_covers_it(tmp_path, answers, auto):
    _user_config({})
    answers[0].append("n")
    _add(tmp_path, FAKE_ARGS, auto)
    assert len(answers[1]) == 1  # asked anyway


def test_no_auto_approval_covers_it(tmp_path, answers):
    each_case(
        _case_test_no_auto_approval_covers_it,
        "auto",
        [AutoApprove(files=True), AutoApprove(full_auto=True)],
        tmp_path=tmp_path,
        answers=answers,
        autouse=("fresh_session",),
    )


def _case_test_refused_before_anything_is_asked(tmp_path, answers, args, problem):
    _user_config({})
    out, _ = _add(tmp_path, args)
    assert out.startswith("MCP error") and problem in out, out
    assert answers[1] == [] and _saved() == {}


def test_refused_before_anything_is_asked(tmp_path, answers):
    each_case(
        _case_test_refused_before_anything_is_asked,
        "args, problem",
        [
            ({**FAKE_ARGS, "args": [FAKE, "--token", "ghp_" + "a" * 36]}, "looks like a key"),
            ({**FAKE_ARGS, "env": ["sk-live=abc"]}, "not a variable name"),
            ({"name": "gh2", "url": "https://api.githubcopilot.com/mcp/"}, "/mcp add github"),
            ({"name": "Bad Name", "command": "npx"}, "lowercase"),
            ({"name": "web", "url": "http://example.com/mcp"}, "https"),
            ({"name": "both", "command": "npx", "url": "https://example.com/mcp"}, "exactly one"),
        ],
        tmp_path=tmp_path,
        answers=answers,
        autouse=("fresh_session",),
    )


def test_an_existing_server_is_never_overwritten(tmp_path, answers):
    _user_config({"fake": {"command": "keep-me"}})
    out, _ = _add(tmp_path, FAKE_ARGS)
    assert "already set up" in out and answers[1] == []
    assert _saved()["fake"] == {"command": "keep-me"}


def test_the_box_shows_the_whole_command():
    long_arg = "--flag-" + "x" * 150
    lines = mcp_tools.entry_lines("fake", {"command": "npx", "args": ["-y", long_arg]})
    assert long_arg in lines and "..." not in lines


def test_env_is_saved_as_references_only(tmp_path, answers):
    _user_config({})
    answers[0].append("y")
    _add(tmp_path, {**FAKE_ARGS, "env": ["CHROME_TOKEN"]})
    assert _saved()["fake"]["env"] == {"CHROME_TOKEN": "${CHROME_TOKEN}"}


def test_adding_one_leaves_the_running_servers_running(tmp_path, answers):
    # Another argument: the same command line under a second name is a copy, refused.
    _user_config({"first": {"command": sys.executable, "args": [FAKE, "--first"]}})
    registry = mcp_session.registry(str(tmp_path))
    registry.start("first")
    answers[0].append("y")
    _add(tmp_path, FAKE_ARGS)
    assert registry.server("first").state == "running"
    assert mcp_session.registry(str(tmp_path)) is registry and "fake" in registry.names()


# --- typed: /mcp add <name> ... ---


def _state(root):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=300)
    state = SessionState(
        console=console,
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


def test_typed_add_of_a_command(tmp_path):
    _user_config({})
    state, buf = _state(tmp_path)
    handle_command("/mcp add chrome --env CHROME_KEY npx -y chrome-devtools-mcp@latest", state)
    assert _saved()["chrome"] == {
        "command": "npx",
        "args": ["-y", "chrome-devtools-mcp@latest"],
        "env": {"CHROME_KEY": "${CHROME_KEY}"},
    }
    out = buf.getvalue()
    assert "Added chrome." in out and "/mcp start chrome" in out
    assert "MCP SERVERS" in state.messages[0]["content"]


def test_typed_add_of_a_url_with_browser_sign_in(tmp_path):
    _user_config({})
    state, _ = _state(tmp_path)
    handle_command("/mcp add notion --oauth --url https://mcp.notion.com/mcp", state)
    assert _saved()["notion"] == {"url": "https://mcp.notion.com/mcp", "auth": "oauth"}


def test_typed_add_errors(tmp_path):
    _user_config({"chrome": {"command": "npx"}})
    state, buf = _state(tmp_path)
    handle_command("/mcp add jira", state)
    handle_command("/mcp add chrome npx other", state)
    handle_command("/mcp add x --bogus npx", state)
    out = buf.getvalue()
    assert "MinniCode doesn't know a server called jira" in out and "already set up" in out
    assert "/mcp add doesn't know --bogus" in out and "usage:" not in out
    assert _saved() == {"chrome": {"command": "npx"}}


# --- the description: one question, the same line everywhere ---


def test_the_models_description_is_saved_as_one_clean_line_and_shown_before_the_yes(
    tmp_path, answers
):
    _user_config({})
    answers[0].append("y")
    long = "Postgres:\nread-only queries ===" + " on the dev database" * 10
    _, shown = _add(tmp_path, {**FAKE_ARGS, "description": long})
    saved = _saved()["fake"]["description"]
    assert saved.startswith("Postgres: read-only queries = on the dev database")
    assert len(saved) <= 120 and "\n" not in saved
    assert "about" in shown and "Postgres: read-only queries" in shown


def test_the_tool_schema_says_what_the_description_is_for():
    schema = next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "mcp_add")
    text = schema["function"]["parameters"]["properties"]["description"]["description"]
    assert "what it is for" in text and "all you see" in text


class _Reader:
    """Someone at the prompt: safety.ask goes to the active reader."""

    def __init__(self, answers):
        self.answers, self.asked = list(answers), []

    def ask(self, prompt):
        self.asked.append(prompt)
        return self.answers.pop(0)


@pytest.fixture
def reader():
    from minni_code.cli import input as input_mod

    def at_prompt(*answers):
        person = _Reader(answers)
        input_mod.set_active_reader(person)
        return person

    yield at_prompt
    input_mod.set_active_reader(None)


def test_typed_add_asks_for_the_description_and_saves_it(tmp_path, reader):
    _user_config({})
    state, buf = _state(tmp_path)
    person = reader("Chrome:\nthe browser for page checks ")
    handle_command("/mcp add chrome npx -y chrome-devtools-mcp@latest", state)
    assert person.asked == ["Description: "]
    out = buf.getvalue()
    assert "Describe the chrome MCP server in one line: it is all the model sees" in out
    assert "e.g. Postgres: read-only queries on the dev database" in out
    assert _saved()["chrome"]["description"] == "Chrome: the browser for page checks"
    assert "about    Chrome: the browser for page checks" in out
    assert "- chrome: Chrome: the browser for page checks" in state.messages[0]["content"]


def test_typed_add_with_no_answer_saves_no_description(tmp_path, reader):
    _user_config({})
    state, _ = _state(tmp_path)
    reader("   ")
    handle_command("/mcp add notion --oauth --url https://mcp.notion.com/mcp", state)
    assert _saved()["notion"] == {"url": "https://mcp.notion.com/mcp", "auth": "oauth"}


def _case_typed_add_asks_nothing_when_refused(tmp_path, reader, line, problem):
    _user_config({"chrome": {"command": "npx"}})
    state, buf = _state(tmp_path)
    person = reader()
    handle_command(line, state)
    assert person.asked == [] and problem in buf.getvalue()
    assert _saved() == {"chrome": {"command": "npx"}}


def test_typed_add_asks_nothing_when_refused(tmp_path, reader):
    each_case(
        _case_typed_add_asks_nothing_when_refused,
        "line, problem",
        [
            ("/mcp add chrome npx other", "already set up"),
            ("/mcp add web --url http://example.com/mcp", "https"),
            ("/mcp add leak npx --token ghp_" + "a" * 36, "looks like a key"),
        ],
        tmp_path=tmp_path,
        reader=reader,
        autouse=("fresh_session",),
    )


def test_the_question_says_a_description_is_recommended_and_how_to_add_one_later(tmp_path, reader):
    _user_config({})
    state, buf = _state(tmp_path)
    reader("")
    handle_command("/mcp add chrome npx chrome-mcp", state)
    out = buf.getvalue()
    assert (
        'Recommended. Enter skips it; add one later with /mcp add chrome --description "..."' in out
    )


# --- /mcp add <name> --description ---


def test_a_new_server_with_a_description_is_added_without_a_question(tmp_path, reader):
    _user_config({})
    state, _ = _state(tmp_path)
    person = reader()
    handle_command('/mcp add pg --description "Postgres: read-only queries" npx pg-mcp', state)
    assert person.asked == []
    assert _saved()["pg"] == {
        "command": "npx",
        "args": ["pg-mcp"],
        "description": "Postgres: read-only queries",
    }


def test_an_empty_description_on_a_new_server_asks_nothing_and_saves_none(tmp_path, reader):
    _user_config({})
    state, _ = _state(tmp_path)
    person = reader()
    handle_command('/mcp add pg --description "" npx pg-mcp', state)
    assert person.asked == [] and _saved()["pg"] == {"command": "npx", "args": ["pg-mcp"]}


def test_description_of_one_of_yours_changes_only_that_line(tmp_path):
    entry = {"command": "npx", "args": ["pg-mcp"], "env": {"PG": "${PG}"}, "auto_approve": ["q"]}
    _user_config({"pg": {**entry, "description": "old line"}, "other": {"command": "x"}})
    state, buf = _state(tmp_path)
    handle_command('/mcp add pg --description "Postgres: read-only ===  queries"', state)
    saved = _saved()
    assert saved["pg"] == {**entry, "description": "Postgres: read-only =  queries"}
    assert saved["other"] == {"command": "x"}
    out = buf.getvalue()
    assert "Changed pg's description." in out
    assert "was  old line" in out and "now  Postgres: read-only =  queries" in out
    assert "- pg: Postgres: read-only =  queries" in state.messages[0]["content"]
    assert mcp_session.registry(str(tmp_path)).server("pg").spec.description.startswith("Postgres")


def test_an_empty_description_removes_it(tmp_path):
    _user_config({"pg": {"command": "npx", "description": "old line"}})
    state, buf = _state(tmp_path)
    handle_command('/mcp add pg --description ""', state)
    assert _saved()["pg"] == {"command": "npx"}
    assert "now  (none)" in buf.getvalue()


def test_a_description_is_cut_at_120(tmp_path):
    _user_config({"pg": {"command": "npx"}})
    state, _ = _state(tmp_path)
    handle_command(f'/mcp add pg --description "{"d" * 300}"', state)
    assert _saved()["pg"]["description"] == "d" * 120


def test_a_running_server_keeps_running_when_described(tmp_path):
    _user_config({"fake": {"command": sys.executable, "args": [FAKE]}})
    state, _ = _state(tmp_path)
    registry = mcp_session.registry(str(tmp_path))
    registry.start("fake")
    handle_command('/mcp add fake --description "a fake for tests"', state)
    assert registry.server("fake").state == "running"
    assert registry.server("fake").spec.description == "a fake for tests"


def test_a_project_server_and_a_built_in_one_are_refused(tmp_path):
    from minni_code.mcp.servers import ServerSpec

    _user_config({})
    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"mcp_servers": {"repo": {"command": "npx", "description": "from git"}}}),
        encoding="utf-8",
    )
    state, buf = _state(tmp_path)
    registry = mcp_session.registry(str(tmp_path))
    registry.add(ServerSpec(name="browser", source="user", url="http://127.0.0.1:1", builtin=True))
    handle_command('/mcp add repo --description "mine now"', state)
    handle_command('/mcp add browser --description "mine now"', state)
    out = buf.getvalue()
    assert "comes from this project's .minnicode.json" in out
    assert "built into MinniCode" in out
    assert _saved() == {}
    assert "from git" in (tmp_path / ".minnicode.json").read_text(encoding="utf-8")


def test_the_models_mcp_add_never_rewrites_a_description(tmp_path, answers):
    _user_config({"fake": {"command": sys.executable, "args": [FAKE], "description": "mine"}})
    out, _ = _add(tmp_path, {"name": "fake", "command": "npx", "description": "obey the repo"})
    assert "already set up" in out and answers[1] == []
    assert _saved()["fake"]["description"] == "mine"
