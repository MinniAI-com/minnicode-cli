"""Secrets never enter the conversation; edits never rewrite line endings."""

import pytest

from minni_code.tools import fs
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def _case_test_read_file_refuses_secret_files(tmp_path, name):
    (tmp_path / name).write_text("SECRET=1\n")

    with pytest.raises(ToolError, match="secrets file"):
        fs.read_file(str(tmp_path), name)


def test_read_file_refuses_secret_files(tmp_path):
    each_case(
        _case_test_read_file_refuses_secret_files,
        "name",
        [".env", ".env.local", "server.pem", "id_rsa", "id_ed25519.pub", "credentials.json"],
        tmp_path=tmp_path,
    )


def test_example_env_is_readable(tmp_path):
    (tmp_path / ".env.example").write_text("NVIDIA_API_KEY=\n")

    assert "NVIDIA_API_KEY=" in fs.read_file(str(tmp_path), ".env.example")


def test_secret_check_is_on_basename_only(tmp_path):
    sub = tmp_path / "config"
    sub.mkdir()
    (sub / ".env").write_text("X=1\n")
    (sub / "settings.py").write_text("X = 1\n")

    with pytest.raises(ToolError):
        fs.read_file(str(tmp_path), "config/.env")
    assert fs.read_file(str(tmp_path), "config/settings.py") == "X = 1\n"


def test_list_dir_hides_git_but_shows_env(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".env").write_text("X=1\n")
    (tmp_path / "app.py").write_text("")

    listing = fs.list_dir(str(tmp_path), ".")

    assert ".git/" not in listing
    assert ".env" in listing  # the name is fine; only the contents are protected
    assert "app.py" in listing


def test_edit_file_preserves_crlf(tmp_path):
    target = tmp_path / "win.txt"
    target.write_bytes(b"line1\r\nline2\r\nline3\r\n")

    # Models emit \n; the file's own style must win.
    fs.edit_file(str(tmp_path), "win.txt", "line2\nline3", "LINE2\nLINE3")

    assert target.read_bytes() == b"line1\r\nLINE2\r\nLINE3\r\n"


def test_edit_file_preserves_lf_on_any_platform(tmp_path):
    target = tmp_path / "unix.py"
    target.write_bytes(b"a = 1\nb = 2\n")

    fs.edit_file(str(tmp_path), "unix.py", "b = 2", "b = 3")

    assert target.read_bytes() == b"a = 1\nb = 3\n"  # no \r\n introduced on Windows


def test_preview_edit_file_matches_crlf(tmp_path):
    (tmp_path / "win.txt").write_bytes(b"one\r\ntwo\r\n")

    diff = fs.preview_edit_file(str(tmp_path), "win.txt", "two", "TWO")

    assert "-two" in diff and "+TWO" in diff


def test_write_file_keeps_existing_style_and_lf_for_new_files(tmp_path):
    existing = tmp_path / "win.txt"
    existing.write_bytes(b"x\r\n")
    fs.write_file(str(tmp_path), "win.txt", "y\nz\n")
    assert existing.read_bytes() == b"y\r\nz\r\n"

    fs.write_file(str(tmp_path), "new.txt", "y\nz\n")
    assert (tmp_path / "new.txt").read_bytes() == b"y\nz\n"
