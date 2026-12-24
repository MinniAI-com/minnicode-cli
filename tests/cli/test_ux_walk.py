"""A UX walk in Claude Code's terminal panel (72 columns)."""

from types import SimpleNamespace

from minni_code.cli import commands


def _skills(n, words=80):
    return [SimpleNamespace(name=f"skill{i}", description="word " * words) for i in range(n)]


def test_help_lists_each_skill_on_one_line_that_fits():
    lines = commands._skill_lines(_skills(3), 72)
    assert len(lines) == 3
    assert all(len(line) <= 72 for line in lines)
    assert all(line.endswith("\u2026") for line in lines)


def test_help_shows_a_few_skills_and_points_at_skills_for_the_rest():
    lines = commands._skill_lines(_skills(commands.HELP_SKILLS_SHOWN + 3, 2), 72)
    assert len(lines) == commands.HELP_SKILLS_SHOWN + 1
    assert lines[-1] == "  and 3 more: /skills lists them all"


def test_short_help_fits_the_panel():
    rows = [r for r in commands.SHORT_HELP.splitlines() if r.startswith("  /")]
    assert rows and all(len(r) <= 72 for r in rows)


def test_a_settings_row_wider_than_the_box_ends_in_an_ellipsis(monkeypatch):
    from minni_code.cli import settings

    monkeypatch.setattr(settings, "_box_width", lambda: 68)
    long = "Models            start on Claude subscription (sonnet), 1 of 4 set up"
    row = settings._fit_row(long)
    assert len(row) == 59 and row.endswith("\u2026")
    assert settings._fit_row("Session  compact at 60k") == "Session  compact at 60k"


def test_a_shell_preview_shortens_long_rules_but_keeps_the_words():
    from minni_code.cli import ui

    line = "=" * 30 + " 1 passed in 0.05s " + "=" * 30
    assert ui._short_rules(line) == "== 1 passed in 0.05s =="
    assert ui._short_rules("a -- b") == "a -- b"


def test_the_shell_preview_in_a_panel_is_one_line_for_pytest_s_summary():
    import io

    from rich.console import Console

    from minni_code.cli import ui

    out = io.StringIO()
    console = Console(file=out, width=72, color_system=None)
    result = "exit code: 0\n" + "=" * 30 + " 1 passed in 0.05s " + "=" * 30
    ui.print_tool_result(console, result, name="run_shell", args={"command": "pytest"})
    assert len([r for r in out.getvalue().splitlines() if r.strip()]) == 1


def test_every_settings_label_has_a_gap_before_its_value(tmp_path):
    import re

    from minni_code.cli import settings
    from minni_code.core.config import Config

    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    state = SimpleNamespace(cfg=cfg, client=None, console=None, save_sessions=True)
    rows = dict(settings.menu_rows(state))
    starts = {re.search(r"\S {2,}", row).end() for row in rows.values()}
    assert len(starts) == 1, rows  # one value column for every row
    assert "Send reports to Minni  off" in rows["helper_sends_reports"]


def test_a_todo_list_this_message_never_touched_is_not_under_the_spinner():
    # A list from a dropped task hung under an unrelated message.
    from minni_code.cli import ui
    from minni_code.tools import todo

    todo.update_todos("", [{"text": "Rewrite tools/model.py", "status": "in_progress"}])
    todo.mark_message_start(todo.current_todos())
    assert todo.live_todos() == []
    import io

    from rich.console import Console

    out = io.StringIO()
    Console(file=out, width=100, color_system=None).print(ui.SpinnerLine("Noodling"))
    assert "Rewrite" not in out.getvalue()
    todo.update_todos("", [{"text": "Write the issues list", "status": "in_progress"}])
    assert [i["text"] for i in todo.live_todos()] == ["Write the issues list"]


def test_a_command_s_output_shows_three_lines_without_blanks():
    import io

    from rich.console import Console

    from minni_code.cli import ui

    out = io.StringIO()
    console = Console(file=out, width=100, color_system=None)
    result = (
        "exit code: 0\n---\n\n Volume in drive C is Windows\n Volume Serial Number is X\n\n"
        " Directory of C:\\x\nfile1\nfile2\nfile3"
    )
    ui.print_tool_result(console, result, name="run_shell", args={"command": "dir"})
    text = out.getvalue()
    assert "Volume in drive C" in text and "Directory of" in text
    assert "file1" not in text and "+3 lines" in text
