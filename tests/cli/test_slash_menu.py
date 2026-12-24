"""The slash menu: typing / lists the commands and the active skills, each with a one-line
description. Driven through a pipe with a dummy output, no terminal needed. The menu fills in
the background, so keys are sent in steps, as a person types, not all at once."""

import asyncio
from types import SimpleNamespace

from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from minni_code.cli.commands import HELP
from minni_code.cli.input import (
    COMMAND_HINTS,
    HINT_WIDTH,
    SLASH_COMMANDS,
    InputReader,
    build_session,
    shown_commands,
    slash_completer,
)
from minni_code.custom import skills as skills_mod

DOWN = "\x1b[B"
UP = "\x1b[A"


def _skill(name, description="", source="user"):
    return SimpleNamespace(name=name, description=description, source=source)


def _rows(completer, text):
    return [
        (c.text, c.display_meta_text)
        for c in completer.get_completions(Document(text), CompleteEvent())
    ]


def _names(completer, text):
    return [name for name, _ in _rows(completer, text)]


def _type(tmp_path, *steps, skills=None, history=None, pause=0.3):
    """(what the prompt returned or None, the text left in the line). Each step is sent after
    a pause; the input is closed at the end, so an unsent line comes back as None."""

    async def go():
        with create_pipe_input() as pipe:
            if history:
                lines = "".join(f"\n+{line}\n" for line in history)
                (tmp_path / "history").write_bytes(lines.encode("utf-8"))
            session = build_session(
                tmp_path / "history", input=pipe, output=DummyOutput(), skills=skills
            )

            async def feed():
                for step in steps:
                    await asyncio.sleep(pause)
                    pipe.send_text(step)
                await asyncio.sleep(pause)
                pipe.close()

            task = asyncio.ensure_future(feed())
            try:
                return await session.prompt_async("you> "), None
            except EOFError:
                return None, session.default_buffer.text
            finally:
                await task

    return asyncio.run(go())


# --- what the menu lists ---


def test_slash_lists_every_command_then_the_skills():
    menu = slash_completer(lambda: [_skill("standup", "Daily note"), _skill("deploy")])
    names = _names(menu, "/")
    shown = shown_commands()  # /spawn and /approve only with run tracking on
    assert names[: len(shown)] == shown
    assert names[len(shown) :] == ["/deploy", "/standup"]


def test_no_menu_for_plain_text_or_after_a_space():
    menu = slash_completer(lambda: [_skill("standup")])
    assert _names(menu, "fix the bug") == []
    assert _names(menu, "/standup today") == []
    assert _names(menu, "/model nvi") == []
    assert _names(menu, "/st\nmore") == []


def test_typing_narrows_the_menu():
    menu = slash_completer(lambda: [_skill("standup")])
    assert _names(menu, "/st") == ["/status", "/star", "/standup"]
    assert _names(menu, "/und") == ["/undo"]
    assert _names(menu, "/nothing-like-this") == []


def test_rows_show_a_description_and_where_a_skill_comes_from():
    menu = slash_completer(
        lambda: [_skill("standup", "Write a standup note"), _skill("ship", "", "project")]
    )
    rows = dict(_rows(menu, "/"))
    assert rows["/status"] == COMMAND_HINTS["/status"]
    assert rows["/standup"] == "Write a standup note  (yours)"
    assert rows["/ship"] == "(no description)  (project)"


def test_a_long_description_is_cut_to_fit():
    menu = slash_completer(lambda: [_skill("long", "word " * 40)])
    hint = dict(_rows(menu, "/lo"))["/long"]
    assert len(hint) <= HINT_WIDTH and hint.endswith("...  (yours)")


def test_trust_is_offered():
    assert "/trust" in SLASH_COMMANDS


def test_every_command_has_a_short_hint_and_is_in_help():
    assert set(COMMAND_HINTS) == set(SLASH_COMMANDS)
    for name, hint in COMMAND_HINTS.items():
        assert hint and len(hint) <= HINT_WIDTH, name
        assert f"\n  {name}" in HELP, name


def test_a_failing_skills_reader_still_lists_the_commands():
    def broken():
        raise OSError("disk gone")

    assert _names(slash_completer(broken), "/") == shown_commands()


def test_skills_are_read_once_per_prompt_not_per_keystroke():
    calls = []
    found = [_skill("standup")]

    def reader():
        calls.append(1)
        return list(found)

    menu = slash_completer(reader)
    for text in ("/", "/s", "/st", "/sta"):
        _names(menu, text)
    assert len(calls) == 1
    found.append(_skill("deploy"))
    assert "/deploy" not in _names(menu, "/")
    menu.refresh()  # the next prompt
    assert "/deploy" in _names(menu, "/")
    assert len(calls) == 2


def test_real_skills_shadowed_and_badly_named_ones_are_left_out(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(skills_mod.config_module, "USER_CONFIG_DIR", home)
    user = home / "skills"
    user.mkdir(parents=True)
    (user / "standup.md").write_text("---\ndescription: Daily note\n---\nDo it.", "utf-8")
    (user / "Bad Name.md").write_text("skipped", "utf-8")
    (user / "status.md").write_text("shadowed by the built-in", "utf-8")
    project = tmp_path / "proj"
    (project / ".minnicode" / "skills").mkdir(parents=True)
    (project / ".minnicode" / "skills" / "standup.md").write_text("shadowed by mine", "utf-8")
    (project / ".minnicode" / "skills" / "ship.md").write_text("Ship it.", "utf-8")

    menu = slash_completer(lambda: skills_mod.active(str(project)).values())
    rows = dict(_rows(menu, "/"))
    skill_rows = {n: h for n, h in rows.items() if n not in SLASH_COMMANDS}
    assert skill_rows == {
        "/ship": "(no description)  (project)",
        "/standup": "Daily note  (yours)",
    }


def test_the_reader_refreshes_skills_at_each_prompt(tmp_path):
    calls = []

    def reader():
        calls.append(1)
        return []

    with create_pipe_input() as pipe:
        r = InputReader(
            console=None,
            history_path=tmp_path / "history",
            io={"input": pipe, "output": DummyOutput()},
            skills=reader,
        )
        assert r.mode == "editor"
        menu = r._session.completer
        _names(menu, "/")
        pipe.send_text("hello\r")
        assert r.read() == "hello"
        _names(menu, "/")
    assert len(calls) == 2


# --- keys, through a real prompt ---


def test_enter_on_a_highlighted_row_fills_it_in_and_a_second_enter_sends(tmp_path):
    sent, _ = _type(tmp_path, "/sta", DOWN, "\r", "\r")
    assert sent == "/status"


def test_enter_on_a_highlighted_row_does_not_send(tmp_path):
    sent, left = _type(tmp_path, "/sta", DOWN, "\r")
    assert sent is None and left == "/status"


def test_skills_can_be_picked_from_the_menu(tmp_path):
    sent, _ = _type(
        tmp_path, "/st", DOWN, DOWN, DOWN, "\r", "\r", skills=lambda: [_skill("standup")]
    )
    assert sent == "/standup"


def test_enter_with_nothing_highlighted_sends_what_was_typed(tmp_path):
    sent, _ = _type(tmp_path, "/model", "\r")
    assert sent == "/model"


def test_esc_closes_the_menu_and_keeps_what_was_typed(tmp_path):
    # A pipe holds a lone Esc until the next key (it could start Alt+Enter); a terminal sends
    # it at once. Without Esc the highlighted /status would stay in the line.
    sent, left = _type(tmp_path, "/sta", DOWN, "\x1b", " ")
    assert sent is None and left == "/sta "


def test_alt_enter_still_inserts_a_newline(tmp_path):
    sent, _ = _type(tmp_path, "line one", "\x1b\r", "line two", "\r")
    assert sent == "line one\nline two"


def test_up_still_searches_history_on_a_normal_line(tmp_path):
    sent, _ = _type(tmp_path, "fix", UP, "\r", history=["unrelated", "fix the bug", "other"])
    assert sent == "fix the bug"


def test_up_on_an_empty_line_recalls_the_last_message(tmp_path):
    sent, _ = _type(tmp_path, UP, "\r", history=["first", "second"])
    assert sent == "second"


def test_up_on_a_slash_line_moves_in_the_menu_not_history(tmp_path):
    sent, _ = _type(tmp_path, "/und", UP, "\r", "\r", history=["/undo-not-this", "other"])
    assert sent == "/undo"


def test_the_menu_floats_over_the_whole_window_and_esc_is_quick(tmp_path):
    # The menu sat in the input frame's float container, one row high, and a
    # lone Esc waited 1.6 s. Both were seen in a real pseudo-console.
    from prompt_toolkit.layout import FloatContainer
    from prompt_toolkit.layout.menus import CompletionsMenu

    from minni_code.cli import input as input_mod

    with create_pipe_input() as pipe:
        session = build_session(tmp_path / "history", input=pipe, output=DummyOutput())
        root = session.layout.container
        assert isinstance(root, FloatContainer)
        assert any(isinstance(f.content, CompletionsMenu) for f in root.floats)
        inner = [c for c in input_mod._walk(root.content) if isinstance(c, FloatContainer)]
        assert inner and not any(
            isinstance(f.content, CompletionsMenu) for c in inner for f in c.floats
        )
        assert session.app.timeoutlen == session.app.ttimeoutlen == input_mod.ESC_WAIT_S <= 0.2
        # It opens under the input, exactly as high as the rows made for it, solid.
        menus = [f for f in root.floats if isinstance(f.content, CompletionsMenu)]
        assert all(f.height is input_mod._menu_rows and not f.transparent() for f in menus)
