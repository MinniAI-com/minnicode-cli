"""E2E persona walks (a first-time user in an empty folder, an experienced coder in a repo): the
fixes they led to."""

from minni_code import safety
from tests.engine.test_agent_edge_cases import _run


def test_exit_typed_alone_leaves_the_terminal(monkeypatch, tmp_path):
    for word in ("exit", "Quit", " exit "):
        code, client = _run(monkeypatch, tmp_path, [word.strip(), "never read"])
        assert code == 0 and client.prompts == []


def test_exit_inside_a_sentence_goes_to_the_model(monkeypatch, tmp_path):
    _, client = _run(monkeypatch, tmp_path, ["how do I exit the program?"])
    assert client.prompts == ["how do I exit the program?"]


def test_aligned_help_text_does_not_warn():
    preview = "   7 +   add <text>   add a task\n   8 +   list         show all tasks\n"
    assert safety.preview_warnings(preview, 200) == []
