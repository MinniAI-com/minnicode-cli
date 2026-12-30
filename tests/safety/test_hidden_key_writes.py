"""Nobody loses a key because MinniCode hides it from the model (test_hidden_keys.py): the file
tools do not write the mark of a hidden key, and a command with one in it does not run. Offline:
a scripted model."""

import pytest

from minni_code.core.config import Config
from minni_code.engine import turn_record
from minni_code.safety import AutoApprove
from minni_code.tools import EXECUTORS, fs
from tests.cases import each_case
from tests.safety.test_hidden_keys import KEY, MARK, _python, _turn

REAL = f"a=1\nkey={KEY}\nb=2\n"
SHOWN = REAL.replace(KEY, MARK)

WRITES = [
    ("write_file", {"path": "pay.ini", "content": SHOWN.replace("a=1", "a=2")}),
    ("write_file", {"path": "new.ini", "content": SHOWN}),
    ("edit_file", {"path": "pay.ini", "old_text": "a=1\n", "new_text": f"a=1\nkey={MARK}\n"}),
    ("edit_file", {"path": "pay.ini", "old_text": SHOWN, "new_text": SHOWN.replace("1", "2")}),
    (
        "multi_edit",
        {
            "edits": [
                {"path": "other.ini", "old_text": "x=1", "new_text": "x=2"},
                {"path": "pay.ini", "old_text": "b=2", "new_text": f"b={MARK}"},
            ]
        },
    ),
    ("multi_edit", {"files": "*.ini", "at": "end", "new_text": f"key={MARK}\n"}),
    (
        "replace_lines",
        {"path": "pay.ini", "start_line": 1, "end_line": 2, "new_text": f"a=2\nkey={MARK}\n"},
    ),
]


def _case_a_write_of_the_mark(monkeypatch, tmp_path, name, args):
    (tmp_path / "pay.ini").write_text(REAL, encoding="utf-8", newline="")
    (tmp_path / "other.ini").write_text("x=1\n", encoding="utf-8", newline="")
    first = ("run_shell", {"command": _python(tmp_path, "print(open('pay.ini').read())")})
    (shown, said), _, asked = _turn(monkeypatch, tmp_path, first, (name, args), mode="normal")
    assert SHOWN.strip() in shown
    assert said.startswith("Tool error: ") and MARK in said and "edit_file" in said, said
    assert asked == ["run_shell"]  # nobody is asked about a write that would lose a key
    assert (tmp_path / "pay.ini").read_text(encoding="utf-8") == REAL
    assert (tmp_path / "other.ini").read_text(encoding="utf-8") == "x=1\n"
    assert not (tmp_path / "new.ini").exists()
    with pytest.raises(fs.ToolError, match="hidden from the model"):
        EXECUTORS[name](str(tmp_path), **args)  # and the tool itself refuses it
    assert (tmp_path / "pay.ini").read_text(encoding="utf-8") == REAL


def test_no_file_tool_writes_the_mark_over_a_key(monkeypatch, tmp_path):
    each_case(
        _case_a_write_of_the_mark,
        "name, args",
        WRITES,
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_the_other_lines_of_that_file_still_change(monkeypatch, tmp_path):
    (tmp_path / "pay.ini").write_text(REAL, encoding="utf-8", newline="")
    edit = ("edit_file", {"path": "pay.ini", "old_text": "b=2", "new_text": "b=3"})
    (said,), _, _ = _turn(monkeypatch, tmp_path, edit)
    assert said.startswith("Replaced 1")
    assert (tmp_path / "pay.ini").read_text(encoding="utf-8") == REAL.replace("b=2", "b=3")


def test_a_file_that_is_about_the_marks_can_be_changed(tmp_path):
    root, doc = str(tmp_path), tmp_path / "help.md"
    text = f"One\nThe model sees {MARK} there.\nLast\n"
    doc.write_text(text, encoding="utf-8", newline="")
    fs.write_file(root, "help.md", text.replace("One", "Two"))
    fs.edit_file(root, "help.md", f"sees {MARK} there", f"gets {MARK} there")
    fs.replace_lines(root, "help.md", 2, 2, f"It gets {MARK}.\n")
    move = [
        {"path": "help.md", "old_text": f"It gets {MARK}.\n", "new_text": ""},
        {"path": "help.md", "old_text": "Last\n", "new_text": f"Last\nIt gets {MARK}.\n"},
    ]
    fs.multi_edit(root, move)
    assert doc.read_text(encoding="utf-8") == f"Two\nLast\nIt gets {MARK}.\n"
    with pytest.raises(fs.ToolError):  # one more than it had: it stands for a key
        fs.write_file(root, "help.md", f"{MARK}\n{MARK}\n")


def test_a_command_with_the_mark_in_it_does_not_run(tmp_path):
    cfg = Config(provider="fake", model=None, root=str(tmp_path))
    refused = lambda command: turn_record._write_refused(  # noqa: E731
        cfg, AutoApprove(root=cfg.root), "run_shell", {"command": command}
    )
    for command in (f"echo 'key={MARK}' > pay.ini", f"sed -i 's/k=.*/k={MARK}/' pay.ini"):
        said = refused(command)
        assert said.startswith("Tool error: not run") and MARK in said, command
    assert refused(f'grep -rn "{MARK}" docs') is None
    assert refused("echo key=$STRIPE_KEY > pay.ini") is None
