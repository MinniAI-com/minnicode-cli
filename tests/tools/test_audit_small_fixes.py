"""Small fixes from an efficiency audit: searchable dot-folders,
an explained empty read range, honest TypeError reporting, a file-count that
does not parse every memory, and shorter tool descriptions with no em dash."""

import json

from rich.console import Console

from minni_code.engine import agent
from minni_code.memory import memorydir
from minni_code.safety import AutoApprove
from minni_code.tools import fs, search
from minni_code.tools.schemas import TOOL_SCHEMAS


def test_search_finds_files_under_dot_folders(tmp_path):
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("name: CI\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("name: CI\n")
    out = search.search_files(str(tmp_path), glob="*.yml", pattern="name: CI")
    assert ".github/workflows/ci.yml:1" in out
    assert ".git/config" not in out


def test_read_file_empty_range_explains_itself(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\n")
    out = fs.read_file(str(tmp_path), "a.py", start_line=10, end_line=20)
    assert "no lines in range 10-20" in out and "has 3 lines" in out
    assert fs.read_file(str(tmp_path), "a.py", start_line=2, end_line=2) == (
        "two\n\n(lines 2-2 of 3)"
    )


def test_a_range_is_read_as_asked_and_says_where_it_ends(tmp_path):
    # Widening a narrow range cost more calls and tokens in the rig A/B; it was taken out.
    (tmp_path / "big.py").write_text("".join(f"line {i}\n" for i in range(1, 601)))
    out = fs.read_file(str(tmp_path), "big.py", start_line=100, end_line=120)
    body, note = out.rsplit("\n(", 1)
    assert body.splitlines()[0] == "line 100" and body.splitlines()[-1] == "line 120"
    assert note.startswith("lines 100-120 of 600; ")  # a long file also points to file_outline
    numbered = fs.read_file(str(tmp_path), "big.py", start_line=100, end_line=120, numbered=True)
    assert numbered.startswith("  100| line 100\n")
    wide = fs.read_file(str(tmp_path), "big.py", start_line=1, end_line=400)
    assert "line 400\n\n(lines 1-400 of 600; " in wide  # a long file also points to file_outline
    assert "(lines" not in fs.read_file(str(tmp_path), "big.py", start_line=500)
    assert "(lines" not in fs.read_file(str(tmp_path), "big.py")


def test_typeerror_inside_a_tool_is_not_reported_as_bad_arguments(tmp_path, monkeypatch):
    def broken(root, path):
        raise TypeError("bug inside the tool")

    monkeypatch.setitem(agent.EXECUTORS, "read_file", broken)
    console = Console(record=True, width=80)
    cfg = type("Cfg", (), {"root": str(tmp_path)})()
    out = agent._execute_tool(console, cfg, AutoApprove(), "read_file", {"path": "x"})
    assert out.startswith("Unexpected error running read_file")
    bad = agent._execute_tool(console, cfg, AutoApprove(), "read_file", {"nope": 1})
    assert bad.startswith("Invalid arguments for read_file")


def test_memory_count_counts_files_without_parsing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        memorydir,
        "on_demand_dir",
        lambda root, scope="project": tmp_path
        / ("OnDemandMemory" if scope == "project" else "none"),
    )
    assert memorydir.memory_count(str(tmp_path)) == 0
    d = tmp_path / "OnDemandMemory"
    d.mkdir()
    (d / "git-rules-1.md").write_text("not even frontmatter")
    (d / "Not_A_Slug.md").write_text("ignored")
    assert memorydir.memory_count(str(tmp_path)) == 1


def test_tool_descriptions_are_short_and_plain():
    text = json.dumps(TOOL_SCHEMAS)
    assert "—" not in text
    assert "allowed list" not in text
    # 2,700 -> 2,850 when replace_lines was added and run_tests grew a paths parameter
    # (anchored edits). 2,850 -> 3,150 for glob, repo_map,
    # web_search and grep's context/output options.
    # 3,150 -> 3,200 for run_shell's background flag: "make an app and open it" had no way
    # through (start is refused, a GUI blocked the session).
    # 3,200 -> 3,250 for "or absolute" on every path parameter and the longer run_shell
    # refusal list: the tools reach any folder now.
    # 3,250 -> 3,450: stop_background and delegate_task.
    # 3,450 -> 3,650: mcp_add, MinniCode adding an MCP server itself.
    # 3,650 -> 3,800: github_token, fixing a GitHub sign-in by asking.
    # 3,800 -> 4,000: minnicode_help and minnicode_state, the in-chat help.
    # 4,000 -> 4,200: minnicode_propose, Fix things for me.
    # 4,200 -> 4,500: the terminal's chrome tool and run_shell's admin flag.
    # 4,500 -> 4,600: list_models, looking apart from switching.
    # 4,600 -> 4,800: save_instruction, standing instructions.
    # 4,800 -> 5,050: customize, every setting changed by asking.
    # 5,050 -> 5,200: chrome's full control (map, keys, tabs, javascript, upload);
    # not a core tool, so a session sees one catalogue line until it loads it.
    # 5,200 -> 5,300: change_folder, work in another folder when asked.
    # 5,300 -> 5,400: read_output, watching a background run; not a core tool.
    # 5,400 -> 5,450: run_shell's window, a terminal the person can watch.
    # 5,450 -> 5,550: look, a picture of a program's window; not a core tool.
    # 5,550 -> 5,700: ask_user, a question instead of a guess; not a core tool.
    # 5,700 -> 5,750: look's question, for a model that gets a description of the picture
    # (the look hand-off).
    # 5,750 -> 5,900: manage_memory, the person's memory changed by asking; not a core tool,
    # so a session sees one catalogue line until it loads it.
    # 5,900 -> 6,000: search_memory (a long index's subset says how many more are saved);
    # not a core tool.
    assert len(text) // 4 < 6_000
    for tool in TOOL_SCHEMAS:
        assert len(tool["function"]["description"]) <= 400, tool["function"]["name"]
