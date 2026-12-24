"""Command output in the console's code page (`dir` in a folder named
"café projet ü" came back to the model and the screen as "caf\ufffd projet \ufffd")."""

import os
import sys

import pytest

from minni_code.tools import shell


def test_a_line_in_the_console_code_page_is_read_in_it(monkeypatch):
    monkeypatch.setattr(shell, "_console_code_page", lambda: "cp437")
    out = shell.decode_output(b" Directory of C:\\caf\x82 projet \x81\r\nok \xe2\x9c\x93\r\n")
    assert "caf\u00e9 projet \u00fc" in out
    assert "ok \u2713" in out  # a UTF-8 line beside it stays UTF-8


def test_nothing_and_text_pass_through():
    assert shell.decode_output(b"") == "" and shell.decode_output(None) == ""
    assert shell.decode_output("already text") == "already text"


@pytest.mark.skipif(sys.platform != "win32", reason="cmd's dir")
def test_dir_in_a_folder_with_accents_reads_back_right(tmp_path):
    folder = tmp_path / "caf\u00e9 projet \u00fc"
    folder.mkdir()
    code, out, how = shell._run_process("dir", str(folder), 20)
    assert how == "done" and code == 0
    assert os.path.basename(str(folder)) in out
