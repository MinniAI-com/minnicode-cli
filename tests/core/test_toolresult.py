"""A tool says whether it failed; nobody reads it off the first word of its text. Offline."""

import ast
import json
from pathlib import Path

from minni_code.cli import event_fields
from minni_code.core import toolresult
from minni_code.llm import providers
from tests.cases import each_case

SRC = Path(__file__).parents[2] / "src"


def test_a_failure_is_text_that_says_so_and_what_is_made_of_it_is_not():
    failed = toolresult.Failure("Tool error: x")
    assert failed == "Tool error: x" and json.dumps(failed) == '"Tool error: x"'
    assert toolresult.failed(failed) and not toolresult.failed("Tool error: x")
    assert not toolresult.failed(failed + " more") and not toolresult.failed(None)
    assert toolresult.failed(toolresult.ended("a", True))
    assert toolresult.failed(toolresult.own_words("Tool error: no such memory"))
    assert not toolresult.failed(toolresult.own_words("Errors: 3 since Monday"))


def test_a_message_carries_it_beside_its_text():
    assert toolresult.message("c", "errors/a.py") == {
        "role": "tool",
        "tool_call_id": "c",
        "content": "errors/a.py",
    }
    said = toolresult.message("c", toolresult.Failure("no such file"))
    assert toolresult.message_failed(json.loads(json.dumps(said)))
    assert type(said["content"]) is str


def test_no_provider_is_sent_minnicodes_own_note():
    call = {"id": "c", "type": "function", "function": {"name": "glob", "arguments": "{}"}}
    messages = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        toolresult.message("c", toolresult.Failure("no such folder")),
    ]
    before = json.dumps(messages)
    for spec in providers.PROVIDERS.values():
        for stream in (True, False):
            body = providers._request(spec, "k", "m", {"messages": messages}, stream)[2]
            assert '"failed"' not in json.dumps(body, default=str), spec.name
    assert json.dumps(messages) == before  # and the conversation keeps it


def test_a_result_is_drawn_as_what_it_was():
    def check(result, summary):
        shown = event_fields.tool_result_fields("glob", {}, result, "")
        assert (shown["summary"] == "Tool error: x") is summary, result

    each_case(
        check,
        "result, summary",
        [("errors/a.py", False), (toolresult.Failure("Tool error: x"), True)],
    )


# The tools whose every answer is MinniCode's own words: agent._execute_tool, or the tool itself,
# reads them with toolresult.own_words.
OWN_WORDS = {
    "tools/fix_tools.py",
    "tools/help_tools.py",
    "tools/memory_manage.py",
    "cli/model_search.py",
}
WRAPPERS = ("Tool error", "Refused", "MCP error", "[timed out after", "git push failed")


def plain_failures(package: str, own_words: set) -> list:
    """Every `return "Tool error: ..."` and the like: it would count as a success everywhere."""
    found = []
    for path in (SRC / package).rglob("*.py"):
        name = path.relative_to(SRC / package).as_posix()
        if name in own_words or name.startswith("_generated/"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            value = node.value if isinstance(node, ast.Return) else None
            if isinstance(value, ast.JoinedStr) and value.values:
                value = value.values[0]
            if isinstance(value, ast.Constant) and str(value.value).startswith(WRAPPERS):
                found.append(f"{name}:{node.lineno}")
    return found


def test_no_tool_returns_a_failure_as_plain_text():
    """Return a toolresult.Failure, or raise ToolError."""
    assert plain_failures("minni_code", OWN_WORDS) == []
