"""MinniCode opened from Claude Code (run in the Claude app's terminal panel):
detection, the Models screen's Enter, Claude Code's skills and commands, and CLAUDE.md said
plainly in the prompt and /status."""

import io
import os

import pytest
from rich.console import Console

from minni_code.cli import models_screen
from minni_code.core import claude_host
from minni_code.core.config import Config
from minni_code.custom import skills
from minni_code.llm import claudecli
from tests.cases import each_case

from .test_models_screen import (  # noqa: F401
    SIGNED_IN,
    labels,
    run,
    scripted,
    user_cfg,  # noqa: F401
)
from .test_models_screen import cfg as screen_cfg

MISSING = (False, claudecli.INSTALL_HELP)


def _case_test_each_claude_code_marker_is_detected(env):
    assert claude_host.inside_claude_code(env)


def test_each_claude_code_marker_is_detected():
    each_case(
        _case_test_each_claude_code_marker_is_detected,
        "env",
        [
            {"TERM_PROGRAM": "claude-desktop"},
            {"CLAUDECODE": "1"},
            {"CLAUDE_CODE_ENTRYPOINT": "cli"},
            {"CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS": "abc"},
        ],
    )


def _case_test_a_plain_terminal_is_not_claude_code(env):
    assert not claude_host.inside_claude_code(env)


def test_a_plain_terminal_is_not_claude_code():
    each_case(
        _case_test_a_plain_terminal_is_not_claude_code,
        "env",
        [{}, {"TERM_PROGRAM": "vscode"}, {"CLAUDECODE": "0"}, {"CLAUDECODE": ""}],
    )


def test_the_suite_runs_as_a_plain_terminal():
    assert not claude_host.inside_claude_code()


def _defaults(monkeypatch, inside, claude):
    seen = []

    def driver(title, text, rows, default):
        seen.append((text, default))
        return None

    monkeypatch.setattr(claude_host, "inside_claude_code", lambda environ=None: inside)
    models_screen.run(
        Console(file=io.StringIO()),
        screen_cfg(),
        driver,
        scripted([]),
        validators={},
        claude=lambda: claude,
        first_run=True,
    )
    return seen[0]


@pytest.mark.usefixtures("claude_plan_on")
def test_from_claude_code_enter_connects_the_signed_in_claude(monkeypatch, user_cfg):  # noqa: F811
    text, default = _defaults(monkeypatch, True, SIGNED_IN)
    assert default == "claude"
    assert models_screen.FROM_CLAUDE_CODE in text


def test_from_claude_code_without_claude_enter_stays_nvidia(monkeypatch, user_cfg):  # noqa: F811
    text, default = _defaults(monkeypatch, True, MISSING)
    assert default == "nvidia" and models_screen.FROM_CLAUDE_CODE not in text


def test_a_plain_terminal_keeps_nvidia_first(monkeypatch, user_cfg):  # noqa: F811
    text, default = _defaults(monkeypatch, False, SIGNED_IN)
    assert default == "nvidia" and models_screen.FROM_CLAUDE_CODE not in text


def test_from_claude_code_claude_is_still_never_turned_on_by_itself(
    monkeypatch, user_cfg  # noqa: F811
):
    monkeypatch.setattr(claude_host, "inside_claude_code", lambda environ=None: True)
    c = screen_cfg()
    assert run(c, scripted([None]), claude=SIGNED_IN, first_run=True) == {}
    assert not c.use_claude


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


GREET = "---\nname: greet\ndescription: Say hello\n---\nReply: Hello from the greet skill.\n"


def test_project_claude_skills_and_commands_are_skills(tmp_path):
    _write(tmp_path / ".claude" / "skills" / "greet" / "SKILL.md", GREET)
    _write(tmp_path / ".claude" / "commands" / "review-risk.md", "# Review the diff\nList it.\n")
    active = skills.active(str(tmp_path))
    assert active["greet"].source == "claude-project"
    assert "Hello from the greet skill" in active["greet"].body
    assert active["review-risk"].description == "Review the diff"
    skill, task = skills.resolve_command(str(tmp_path), "/greet")
    assert skill.name == "greet" and task == "Follow the skill greet."
    lines = "\n".join(skills.listing(str(tmp_path)))
    assert "/greet (Claude Code, project) Say hello" in lines


def test_user_claude_skills_and_commands_come_from_claude_code_folder(tmp_path, monkeypatch):
    home = tmp_path / "claude-home"
    _write(home / "skills" / "deploy" / "SKILL.md", "---\ndescription: Ship it\n---\nGo.\n")
    _write(home / "commands" / "standup.md", "Write my standup.\n")
    monkeypatch.setenv(claude_host.DIR_ENV, str(home))
    project = tmp_path / "proj"
    project.mkdir()
    active = skills.active(str(project))
    assert active["deploy"].source == "claude-user" and active["deploy"].body == "Go."
    assert active["standup"].description == "Write my standup."


def test_minnicode_own_skill_wins_over_claude_code(tmp_path):
    _write(tmp_path / ".minnicode" / "skills" / "greet.md", "minni version")
    _write(tmp_path / ".claude" / "skills" / "greet" / "SKILL.md", GREET)
    assert skills.active(str(tmp_path))["greet"].body == "minni version"
    shadowed = {(s.name, s.source): s.shadowed_by for s in skills.find(str(tmp_path))}
    assert shadowed[("greet", "claude-project")] == "the project skill"


def test_a_claude_skill_named_like_a_builtin_is_shadowed(tmp_path):
    _write(tmp_path / ".claude" / "commands" / "help.md", "not this")
    assert "help" not in skills.active(str(tmp_path))


def test_a_claude_skill_is_fenced_as_text_and_names_its_source(tmp_path):
    _write(tmp_path / ".claude" / "skills" / "greet" / "SKILL.md", GREET)
    skill = skills.active(str(tmp_path))["greet"]
    out, labels_ = skills.for_message(str(tmp_path), "hi", set(), typed=skill)
    assert labels_ == ["skill/greet"]
    assert "project's Claude Code folder" in out


@pytest.mark.skipif(os.name != "nt" and os.geteuid() == 0, reason="root ignores modes")
def test_a_claude_skill_through_a_link_is_not_read(tmp_path):
    outside = tmp_path / "outside"
    _write(outside / "SKILL.md", GREET)
    project = tmp_path / "proj"
    (project / ".claude" / "skills").mkdir(parents=True)
    try:
        os.symlink(outside, project / ".claude" / "skills" / "greet", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert "greet" not in skills.active(str(project))


def test_no_claude_code_files_changes_nothing(tmp_path):
    assert skills.find(str(tmp_path)) == []


def test_claude_md_header_says_it_is_the_whole_file(tmp_path):
    from minni_code.memory import loader

    _write(tmp_path / "CLAUDE.md", "Always answer in short sentences.\n")
    prompt = loader.load_system_prompt(Config(provider="nvidia", model=None, root=str(tmp_path)))
    assert "The text below is the whole of CLAUDE.md, already loaded" in prompt
    assert "Always answer in short sentences." in prompt


def test_status_names_a_loaded_claude_md(tmp_path):
    from minni_code.cli.commands import SessionState, handle_command
    from minni_code.safety import AutoApprove

    _write(tmp_path / "CLAUDE.md", "Notes.\n")
    buf = io.StringIO()
    state = SessionState(
        console=Console(file=buf, width=200),
        cfg=Config(provider="nvidia", model=None, root=str(tmp_path)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    handle_command("/status", state)
    assert "agent notes: CLAUDE.md (the project's own, loaded, read only)" in buf.getvalue()


def test_status_without_agent_notes_has_no_such_line(tmp_path):
    from minni_code.cli.commands import SessionState, handle_command
    from minni_code.safety import AutoApprove

    buf = io.StringIO()
    state = SessionState(
        console=Console(file=buf, width=200),
        cfg=Config(provider="nvidia", model=None, root=str(tmp_path)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    handle_command("/status", state)
    assert "agent notes:" not in buf.getvalue()


def test_the_nvidia_offer_asks_once_and_never_says_free():
    from minni_code.cli import onboarding

    seen = []

    def choose(title, text, rows, default):
        seen.append((title, text))
        return None

    onboarding.offer_nvidia_once(Console(file=io.StringIO()), choose, lambda *a, **k: None)
    title, text = seen[0]
    assert title == "Add an NVIDIA key?" and "?" not in text
    assert "free" not in (title + text).lower()


def test_a_narrower_window_redraws_the_setup_card_once():
    from minni_code.cli import ui

    out = io.StringIO()
    console = Console(file=out, width=72)
    cols = [100, 76, 72, 72]
    drawn = []

    def redraw():
        drawn.append(72)
        return 72

    watch = ui.redraw_when_narrower(console, 76, redraw, columns=lambda: cols.pop(0))
    assert watch.check() is False  # wider: nothing to do
    assert watch.check() is False  # the same width: nothing
    assert watch.check() is True  # narrower: cleared and drawn again
    assert watch.check() is False  # now drawn at 72
    assert drawn == [72] and watch.redraws == 1
    assert "\x1b[2J\x1b[H" in out.getvalue()


def test_the_watch_never_starts_outside_a_terminal():
    from minni_code.cli import ui

    console = Console(file=io.StringIO(), force_terminal=False)
    with ui.redraw_when_narrower(console, 76, lambda: 76) as watch:
        assert watch._thread is None


def test_the_setup_card_menu_still_answers_from_a_pipe(monkeypatch):
    from minni_code.cli import settings

    answers = iter(["2"])
    monkeypatch.setattr(settings, "_ask", lambda console, prompt: next(answers))
    choose = settings.plain_choose(Console(file=io.StringIO(), width=72))
    assert choose("Models", "Pick one.", [("a", "One"), ("b", "Two")], "a") == "b"
