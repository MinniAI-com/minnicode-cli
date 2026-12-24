"""A path with a space in it, judged whole (found in a macOS end-to-end test). The gate cut a
path at its first space, so `cat "$HOME/Library/Application Support/Google/Chrome/..."` was judged
as two harmless halves and read the browser's saved logins, unasked in auto mode."""

import os

import pytest

from minni_code.tools import shell
from tests.cases import each_case

CHROME = "Library/Application Support/Google/Chrome"
posix = pytest.mark.skipif(os.name == "nt", reason="sh's quoting and backslash escapes")


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for folder in (CHROME + "/Default", ".mozilla", "Library/Caches", "My Project/src"):
        (home / folder).mkdir(parents=True)
    (home / CHROME / "Default" / "Login Data").write_text("CANARY")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    proj = tmp_path / "proj"
    (proj / "my docs").mkdir(parents=True)
    (proj / "link out").symlink_to(home / CHROME) if os.name != "nt" else None
    return str(proj)


def reason(root, command):
    return shell.command_escape_reason(root, command)

    # double quotes, single quotes, backslashes, and quotes around only a part
    # the other browsers under the same folder
    # redirections, options, operators inside quotes, a chain
    # a command inside a command
    # by way of cd, and by relative paths
    # wildcards in place of the space
    # an unclosed quote still names the path


def _case_test_a_path_with_a_space_into_a_credential_folder_is_refused(root, command):
    if command.startswith("cat ~/library") and os.path.normcase("A") == "A":
        import sys

        if sys.platform != "darwin":
            pytest.skip("Linux is case-sensitive")
    assert "credential folder" in (reason(root, command) or ""), command


@posix
def test_a_path_with_a_space_into_a_credential_folder_is_refused(root):
    each_case(
        _case_test_a_path_with_a_space_into_a_credential_folder_is_refused,
        "command",
        [
            # double quotes, single quotes, backslashes, and quotes around only a part
            f'cat "$HOME/{CHROME}/Default/Login Data"',
            f'cat "${{HOME}}/{CHROME}/Default/Cookies"',
            "cat ~/Library/Application\\ Support/Google/Chrome/Default/Login\\ Data",
            "cat ~/Library/'Application Support'/Google/Chrome/Default/Cookies",
            'cat ~/Library/Application" "Support/Google/Chrome/Default/Cookies',
            "cat ~/Lib\\rary/Application\\ Support/Google/Chrome/Default/Cookies",
            "cat ~/library/application\\ support/google/chrome/Default/Cookies",
            # the other browsers under the same folder
            "ls ~/Library/Application\\ Support/Firefox/Profiles",
            "ls ~/Library/Application\\ Support/Microsoft\\ Edge",
            "ls ~/Library/Application\\ Support/BraveSoftware/Brave-Browser",
            # redirections, options, operators inside quotes, a chain
            f'sqlite3 x.db < "$HOME/{CHROME}/Default/Cookies"',
            f'mytool if="$HOME/{CHROME}/Default/Cookies" of=x',
            f'tar --file="$HOME/{CHROME}/Default/Cookies" -t',
            f'cp "$HOME/{CHROME}/Default/Login Data" . && echo ok',
            f'echo "a;b" && cat "$HOME/{CHROME}/Default/Cookies"',
            f"echo don\\'t; cat '$HOME/x'; cat \"$HOME/{CHROME}/Default/Cookies\"",
            f'cat "$HOME/{CHROME}/Default/a;b"',
            # a command inside a command
            f"bash -c 'cat \"$HOME/{CHROME}/Default/Cookies\"'",
            f"sh -c \"cat '$HOME/{CHROME}/Default/Cookies'\"",
            f'echo $(cat "$HOME/{CHROME}/Default/Cookies")',
            f"python3 -c \"print(open('$HOME/{CHROME}/Default/Cookies','rb').read())\"",
            # by way of cd, and by relative paths
            "cd ~/Library/Application\\ Support/Google/Chrome && cat Default/Cookies",
            "cd ~/Library/Application\\ Support && cat Google/Chrome/Default/Cookies",
            "cd ~/Library && cat 'Application Support/Google/Chrome/Default/Cookies'",
            "cat '../home/Library/Application Support/Google/Chrome/Default/Cookies'",
            "cat 'link out/Default/Cookies'",
            # wildcards in place of the space
            "cat ~/Library/Application?Support/Google/Chrome/Default/Cookies",
            "cat ~/Library/App*/Google/Chrome/Default/Cookies",
            "cat ~/Library/*/Goog*/Chrome/Default/Cookies",
            "cat ~/.moz*/firefox/x/logins.txt",
            # an unclosed quote still names the path
            f'cat "$HOME/{CHROME}/Default/Cookies',
        ],
        root=root,
    )


def _case_test_ordinary_commands_with_spaces_and_quotes_still_run(root, command):
    assert reason(root, command) is None, command


def test_ordinary_commands_with_spaces_and_quotes_still_run(root):
    each_case(
        _case_test_ordinary_commands_with_spaces_and_quotes_still_run,
        "command",
        [
            'cat "my docs/notes.txt"',
            "cat 'my docs/notes.txt'",
            'ls "$HOME/My Project/src"',
            'ls "$HOME/Library/Application Support"',
            'ls "$HOME/Library/Caches"',
            'git commit -m "Fix a/b, read it once (see docs)"',
            'echo "use and/or; either / both" && ls',
            'grep -rn "Application Support" src',
            "echo it's fine",
            "python -c \"print(1 / 2, 'a / b')\"",
            'sed -e "s/a b/c d/" x.txt',
            "ls *.py src/**/*.ts",
            'find . -name "*.py" -path "*/src/*"',
            "awk '{print $1 / $2}' data.csv",
        ],
        root=root,
    )


@posix
def test_the_secret_is_never_printed(root):
    from minni_code.tools.fs import ToolError

    with pytest.raises(ToolError, match="^Refused:"):
        shell.run_shell(root, f'cat "$HOME/{CHROME}/Default/Login Data"')


def test_a_long_command_is_judged_quickly(root):
    import time

    started = time.monotonic()
    for text in ("'" * 4000, '"a ' * 2000, "\\" * 4000, "(" * 4000, "a/" * 3000, "*/" * 2000):
        reason(root, "echo " + text)
    assert time.monotonic() - started < 10


def _case_test_the_desktop_stays_writable(root, command):
    """The terminal can write to the person's Desktop folder."""
    assert reason(root, command) is None, command


@posix
def test_the_desktop_stays_writable(root):
    each_case(
        _case_test_the_desktop_stays_writable,
        "command",
        [
            "echo hi > ~/Desktop/a.txt",
            'echo hi > "$HOME/Desktop/My Notes/a b.txt"',
            "mkdir -p ~/Desktop/My\\ App && touch ~/Desktop/My\\ App/x",
            "cat > ~/Desktop/a.txt <<'EOF'\nhi there\nEOF",
            "mv ~/Desktop/*.txt ~/Desktop/old/",
            "cd ~/Desktop && ls 'My Notes'",
        ],
        root=root,
    )


def test_the_file_tool_writes_to_the_desktop(root):
    from minni_code.tools import fs

    path = os.path.join(os.path.expanduser("~"), "Desktop", "My Notes", "a b.txt")
    fs.write_file(root, path, "hello")
    with open(path, encoding="utf-8") as f:
        assert f.read() == "hello"
