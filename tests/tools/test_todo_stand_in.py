"""A stand-in word is never a todo (the screen showed "_todos_placeholder" on Haiku)."""

import pytest

from minni_code.tools import todo
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def _case_test_a_stand_in_word_is_refused_as_a_todo(tmp_path, text):
    todo.clear_todos()
    with pytest.raises(ToolError):
        todo.update_todos(str(tmp_path), [{"text": text, "status": "pending"}])
    assert todo.current_todos() == []


def test_a_stand_in_word_is_refused_as_a_todo(tmp_path):
    each_case(
        _case_test_a_stand_in_word_is_refused_as_a_todo,
        "text",
        ["_todos_placeholder", "placeholder", "_placeholder_"],
        tmp_path=tmp_path,
    )


def test_a_real_todo_that_mentions_a_placeholder_is_kept(tmp_path):
    todo.clear_todos()
    todo.update_todos(str(tmp_path), [{"text": "Replace the placeholder in config.py"}])
    assert todo.current_todos()[0]["text"] == "Replace the placeholder in config.py"
    todo.clear_todos()
