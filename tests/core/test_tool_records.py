"""A tool's one record (core/tool_records.py) says all the engine asks about it: these tests name
what a new one lacks, and any list of tools written by hand beside the records."""

import ast
import importlib
import inspect
import pathlib

from minni_code import tools
from minni_code.core import tool_records as records
from minni_code.custom import agents, checks
from minni_code.engine import agent
from minni_code.safety import child_rules, startup_file
from minni_code.tools import fs, schemas

SRC = pathlib.Path(records.__file__).resolve().parents[2]
TOOLS = records.TOOLS


def _wrong(which, says) -> list:
    return [f"{tool.name}: {says}" for tool in TOOLS if which(tool)]


def _function(named: str):
    module, _, function = named.partition(":")
    return getattr(importlib.import_module(f"minni_code.{module}"), function)


def _strings(schema: dict, inside: str = "") -> set:
    """The text arguments a schema takes, the ones of each item of a list as "edits.path"."""
    found = set()
    for name, prop in (schema.get("properties") or {}).items():
        if prop.get("type") == "string" and not prop.get("enum"):
            found.add(inside + name)
        elif prop.get("type") == "array":
            found |= _strings(prop.get("items") or {}, f"{name}.")
    return found


def test_every_record_is_whole():
    risks, answers = (records.SAFE, records.RISKY), (
        records.ENTER,
        records.TYPED,
        records.EVERY_TIME,
    )
    kinds = {
        records.READS,
        records.EDITS,
        records.MOVES,
        records.DELETES,
        records.RUNS,
        records.GIT,
        records.SAVES,
        records.CUSTOMIZES,
        records.OUTSIDE,
        records.SESSION,
    }
    childs = (records.REFUSED, records.HELP, records.ALWAYS, records.BY_GRANT)
    wrong = (
        _wrong(lambda t: not t.description or not t.line, "no description or line")
        + _wrong(
            lambda t: not t.label or "_" in t.label or not t.label[0].isupper(),
            "label is what the person reads: plain words, never the tool's own name",
        )
        + _wrong(lambda t: t.risk not in risks, "risk is SAFE or RISKY")
        + _wrong(
            lambda t: t.risk == records.RISKY and not t.preview,
            "asks first, so give a preview, or ITSELF when the call is what to show",
        )
        + _wrong(
            lambda t: t.risk == records.RISKY and t.yes not in answers,
            "asks first, so say what answers it: ENTER, TYPED or EVERY_TIME",
        )
        + _wrong(lambda t: not t.does or not set(t.does) <= kinds, "say what it does")
        + _wrong(
            lambda t: records.RUNS in t.does and t.risk == records.RISKY and t.yes == records.ENTER,
            "runs a command, so a bare Enter must not start it",
        )
        + _wrong(
            lambda t: {records.RUNS, records.GIT} & set(t.does)
            and t.risk == records.RISKY
            and t.undo == records.NOTHING,
            "/undo cannot take it back, so say what /undo calls it",
        )
        + _wrong(
            lambda t: t.beside and set(t.does) != {records.READS},
            "does more than read, so it may not run beside another call",
        )
        + _wrong(
            lambda t: t.helper and (set(t.does) != {records.READS} or t.risk != records.SAFE),
            "delegate_task's helper only reads",
        )
        + _wrong(
            lambda t: t.child not in childs and not isinstance(t.child, records.Group),
            "say whether a child agent has it",
        )
        + _wrong(
            lambda t: isinstance(t.child, records.Group) and t.child.name not in agents.GROUP_ORDER,
            f"its group is one of {agents.GROUP_ORDER}",
        )
    )
    assert not wrong, "\n".join(wrong)
    assert len({t.name for t in TOOLS}) == len(TOOLS)
    places = [t.child[:2] for t in TOOLS if isinstance(t.child, records.Group)]
    assert len(set(places)) == len(places), "two tools have one place in a group"
    assert [t.line == records.WITH_A_SERVER for t in TOOLS] == sorted(
        t.line == records.WITH_A_SERVER for t in TOOLS
    ), "a new tool goes above the two of an MCP server"


def test_a_tool_that_changes_files_misses_no_rule():
    """/undo, the nested notes, the "you have not read this file" refusal, the person's own
    forbid_edit rules, the startup files and the trimmed arguments all come from the record."""
    changes = [t for t in TOOLS if t.name in records.CHANGES_FILES]
    assert len(changes) >= 6
    wrong = []
    for tool in changes:
        texts = _strings(tool.parameters)
        named = {arg for arg in texts if arg.split(".")[-1] in tool.texts}
        if tool.risk != records.RISKY or tool.preview in ("", records.ITSELF):
            wrong.append(f"{tool.name}: changes files, so it is RISKY and has a preview")
        if tool.undo != records.TAKES_BACK:
            wrong.append(f"{tool.name}: changes files, so /undo TAKES_BACK")
        if not tool.files:
            wrong.append(f"{tool.name}: `files` says which arguments name them")
        unnamed = texts - set(tool.files) - named - {tool.pattern}
        if unnamed:
            wrong.append(f"{tool.name}: {sorted(unnamed)} in no field")
        if records.EDITS in tool.does:
            if tool.replaces not in (records.WHOLE, records.LINES, records.PART):
                wrong.append(f"{tool.name}: `replaces` says how it lands on a file that is there")
            if not tool.texts:
                wrong.append(f"{tool.name}: `texts` says which arguments carry the text")
        if tool.replaces in (records.WHOLE, records.LINES) and tool.files != ("path",):
            wrong.append(f"{tool.name}: a WHOLE or LINES edit names its file `path`")
    assert not wrong, "\n".join(wrong)


def test_the_rules_find_the_file_of_every_tool_that_changes_one(tmp_path, monkeypatch):
    """Not from the record's words but from each rule's own answer to a call."""
    home = tmp_path.parent / "someone"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    startup = str(home / ".ssh" / "rc")
    for tool in TOOLS:
        args: dict = {}
        for arg in tool.files:
            outer, _, inner = arg.partition(".")
            args[outer] = [{inner: startup}] if inner else startup
        if not args or tool.name not in records.CHANGES_FILES:
            continue
        assert startup in agent._snapshot_paths(tool.name, args), tool.name
        assert startup in agent._nested_memory_touch_paths(tool.name, args), tool.name
        assert any(p.endswith(".ssh/rc") for p in checks._paths(str(tmp_path), args)), tool.name
        if records.DELETES not in tool.does:
            assert startup_file(tool.name, args, str(tmp_path)), tool.name
        if tool.replaces == records.WHOLE:
            assert fs.saved_whole(tool.name, args) == startup, tool.name


def test_every_runner_and_preview_is_there_and_takes_what_the_model_sends():
    build = (SRC / "minni_code" / "tools" / "__init__.py").read_text(encoding="utf-8")
    imported = {
        f"{node.module.removeprefix('minni_code.')}.{alias.name}"
        for node in ast.walk(ast.parse(build))
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    for tool in TOOLS:
        for named in (tool.runner, tool.preview):
            if named in ("", records.MCP, records.ITSELF):
                continue
            assert callable(_function(named)), f"{tool.name}: no {named}"
            module = named.partition(":")[0]
            assert module in imported, f"import {module} in tools/__init__.py: the exe follows it"
        if tool.runner == records.MCP:
            assert tool.name not in tools.EXECUTORS
            continue
        sent = dict.fromkeys(tool.parameters["properties"])
        inspect.signature(tools.EXECUTORS[tool.name]).bind("/root", **sent)
        if tool.preview not in ("", records.ITSELF):
            inspect.signature(tools.PREVIEWS[tool.name]).bind("/root", **sent)


def test_what_never_loses_its_guard():
    """Whatever a record says, these stay as strict as they are."""
    from minni_code import safety

    never = {"mcp_call", "mcp_start", "mcp_add", "github_token", "browser_host"}
    never |= {"save_instruction", "customize", "change_folder"}
    assert never <= safety.NEVER_AUTO_TOOLS
    assert never | {"run_shell", "delete_file", "git_push", "pr_create", "fetch_url"} <= set(
        safety.EXPLICIT_YES_TOOLS
    )
    assert not safety._AUTO_APPROVABLE & (safety.EXPLICIT_YES_TOOLS | {"git_commit", "chrome"})
    outside = {"fetch_url", "web_search", "mcp_call", "mcp_tools", "delegate_task", "chrome"}
    assert outside <= safety.OUTSIDE_TOOLS
    assert not outside & safety.OWN_WORDS_TOOLS
    refused = {"git_push", "git_commit", "git_checkout_branch", "pr_create", "delegate_task"}
    refused |= {"mcp_add", "mcp_start", "github_token", "chrome", "customize", "save_instruction"}
    assert refused <= child_rules.REFUSED_TOOLS
    safe = {t.name for t in TOOLS if t.risk == records.SAFE}
    assert not safe & (records.CHANGES_FILES | records.doing(records.GIT) | {"run_shell"})


def test_no_list_of_tools_is_kept_by_hand():
    """A list beside the records is one a new tool is missing from. Naming one tool or two where
    the code is about those (`if name in ("mcp_tools", "mcp_call")`) is not a list."""
    names = {tool.name for tool in TOOLS} | {"load_tools"}
    found = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name == "tool_records.py" or "_generated" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        kept = set()
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                kept |= {id(each) for each in ast.walk(node.value)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                items = node.keys
            elif isinstance(node, (ast.Set, ast.List, ast.Tuple)):
                items = node.elts
            else:
                continue
            mine = {i.value for i in items if isinstance(i, ast.Constant)} & names
            if len(mine) > 2 or (len(mine) == 2 and id(node) in kept):
                found.append(f"{path.relative_to(SRC)}:{node.lineno}: {sorted(mine)}")
    assert not found, "build it from core/tool_records.py:\n" + "\n".join(found)


def test_a_request_carries_the_records_word_for_word():
    every = schemas.TOOL_SCHEMAS + schemas.MCP_TOOL_SCHEMAS
    assert [t["function"]["name"] for t in every] == [tool.name for tool in TOOLS]
    for sent, tool in zip(every, TOOLS, strict=True):
        assert sent["function"]["description"] == tool.description
        assert sent["function"]["parameters"] == tool.parameters
        assert list(sent) == ["type", "function"]
        assert list(sent["function"]) == ["name", "description", "parameters"]


def test_the_rule_for_a_long_file_comes_before_the_first_one():
    """It was only in editing.md, which arrives with the first edit: the first file of a new game
    passed the reply limit and was thrown away whole."""
    [told] = [t.description for t in records.TOOLS if t.name == "write_file"]
    assert "write a first part, append the rest with edit_file" in told
