"""Waste found in a 492-call session (Kimi, Nemotron and DeepSeek): the model
read MinniCode's own source through `python -c` one-liners because search_files walked a
second checkout and a downloaded VS Code, and those one-liners crashed on cp1252."""

import os

from minni_code.tools import schemas, search, shell


def test_the_search_walk_skips_worktrees_and_downloaded_tools(tmp_path):
    for folder in (".worktrees/feature/src", "editor/.vscode-test/app", ".ruff_cache/x", "src"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "a.py").write_text("def target():\n    pass\n", encoding="utf-8")
    walked = {os.path.relpath(d, tmp_path) for d, _ in search._walk(str(tmp_path))}
    assert "src" in walked
    assert not any(p.startswith((".worktrees", ".ruff_cache")) for p in walked)
    assert not any(".vscode-test" in p for p in walked)


def test_python_in_a_command_writes_utf8(monkeypatch):
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    assert shell.child_env()["PYTHONIOENCODING"] == "utf-8"
    monkeypatch.setenv("PYTHONIOENCODING", "latin-1")
    assert shell.child_env()["PYTHONIOENCODING"] == "latin-1"  # the user's own setting wins


def test_run_shell_points_reads_at_the_file_tools():
    (desc,) = [
        s["function"]["description"]
        for s in schemas.TOOL_SCHEMAS
        if s["function"]["name"] == "run_shell"
    ]
    assert "read_file" in desc and "python -c" in desc
