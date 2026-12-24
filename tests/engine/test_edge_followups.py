"""Follow-ups from the live edge drive: refused tools leave no undo entry, secret refusal
wording fits any operation, markup-laden file content survives the approval path."""

import io

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine.history import FileHistory
from minni_code.safety import AutoApprove


def _cfg(root) -> Config:
    return Config(provider="nvidia", model=None, root=str(root))


def _console(answer="y"):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    console.input = lambda *a, **k: answer
    return console, buf


def test_refused_delete_of_secret_leaves_no_undo_entry(tmp_path):
    (tmp_path / ".env").write_text("X=1\n")
    console, buf = _console()
    history = FileHistory()

    result = agent_mod._execute_tool(
        console, _cfg(tmp_path), AutoApprove(), "delete_file", {"path": ".env"}, history
    )

    assert result.startswith("Tool error:") and "Refusing to touch" in result
    assert "read" not in result.split("Refusing")[1][:40]
    assert len(history) == 0 and history.paths_since(0) == []
    assert (tmp_path / ".env").read_text() == "X=1\n"


def test_failed_edit_leaves_no_undo_entry(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    console, _ = _console()
    history = FileHistory()

    result = agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(files=True),
        "edit_file",
        {"path": "a.py", "old_text": "nope", "new_text": "y"},
        history,
    )

    assert "old_text not found" in result and len(history) == 0


def test_write_file_with_markup_content_through_approval(tmp_path):
    console, buf = _console("y")
    history = FileHistory()
    content = "[bold]not markup[/bold]\n[/red] stray tag\n"

    result = agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(),
        "write_file",
        {"path": "notes/markup.md", "content": content},
        history,
    )

    assert result.startswith("Wrote")
    assert (tmp_path / "notes" / "markup.md").read_text() == content
    out = buf.getvalue()
    assert "+ [/red] stray tag" in out  # diff preview shown literally
    assert len(history) == 1 and history.paths_since(0) == ["notes/markup.md"]


def test_history_discard_bounds():
    h = FileHistory()
    h.discard(0)
    h.discard(3)  # more than exists: no error
    assert len(h) == 0
