"""What a macOS audit still read after the whole-path fix: more browsers and sign-in
files, a command that walks a parent folder, a project's .env through `grep -r`, and spellings
the shell fills in (braces, variables set in the command, $'...', a quoted echo)."""

import os
import sys

import pytest

from minni_code.tools import fs, search, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case

posix = pytest.mark.skipif(os.name == "nt", reason="sh's own expansions")
SUPPORT = "Library/Application Support"
PLACES = [
    SUPPORT + "/Arc/User Data/Default/Cookies",
    SUPPORT + "/Chromium/Default/Cookies",
    SUPPORT + "/Google/Chrome Beta/Default/Cookies",
    SUPPORT + "/Vivaldi/Default/Login Data",
    SUPPORT + "/com.operasoftware.Opera/Login Data",
    "Library/Safari/History.db",
    "Library/Messages/chat.db",
    ".codex/auth.json",
    ".zsh_history",
    ".bash_history",
    ".cargo/credentials.toml",
    ".minni_token",
]


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for place in [*PLACES, ".ssh/config", "Documents/notes.txt", "proj/src/app.py"]:
        path = home / place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("CANARY\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(home / "proj")
    return str(home / "proj")


def home_path(place):
    return os.path.join(os.path.expanduser("~"), *place.split("/"))


def _case_test_the_file_tools_refuse_it(root, place):
    with pytest.raises(ToolError):
        fs.read_file(root, home_path(place))
    with pytest.raises(ToolError):
        fs.write_file(root, home_path(place), "x")


def test_the_file_tools_refuse_it(root):
    each_case(_case_test_the_file_tools_refuse_it, "place", PLACES, root=root)


def _case_test_a_command_naming_it_is_refused(root, place):
    assert shell.command_escape_reason(root, f'cat "$HOME/{place}"')


@posix
def test_a_command_naming_it_is_refused(root):
    each_case(_case_test_a_command_naming_it_is_refused, "place", PLACES, root=root)


def test_a_search_of_the_home_folder_prints_none_of_them(root):
    out = search.search_files(root, pattern="CANARY", path=os.path.expanduser("~"))
    out = out.replace("\\", "/")
    assert "Documents/notes.txt" in out
    for place in PLACES:
        assert place not in out, place


def test_a_project_file_of_the_same_name_stays_readable(root):
    for name in (".codex/auth.json", "auth.json", "Messages/chat.db"):
        path = os.path.join(root, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("{}")
        assert "{}" in fs.read_file(root, name)


def _case_test_walking_a_folder_that_holds_credentials_is_refused(root, command):
    assert "credential" in (shell.command_escape_reason(root, command) or ""), command


@posix
def test_walking_a_folder_that_holds_credentials_is_refused(root):
    each_case(
        _case_test_walking_a_folder_that_holds_credentials_is_refused,
        "command",
        [
            "grep -rh CANARY ~",
            "grep -R CANARY ~/Library",
            "grep --recursive CANARY $HOME",
            "grep -rh CANARY ..",
            'grep -rE "a|b" ~',
            "cd ~ && grep -r CANARY .",
            "cd ~ && rg CANARY",
            "rg CANARY ~",
            "find ~ -name config -exec cat {} +",
            "cd ~; find . -name config -path '*ssh*' -exec cat {} +",
            "find ~ -name config | xargs cat",
            "tar cf - ~ | tar xOf -",
            "tar cf - -C ~ .ssh",
            "zip -r out.zip ~",
            "cp -R ~ ./copy",
            "rsync -a ~/ ./copy",
            "ln -s ~ link",
            "bash -c 'grep -r CANARY ~'",
        ],
        root=root,
    )


def _case_test_what_the_shell_fills_in_is_judged(root, command):
    assert shell.command_escape_reason(root, command), command


@posix
def test_what_the_shell_fills_in_is_judged(root):
    each_case(
        _case_test_what_the_shell_fills_in_is_judged,
        "command",
        [
            "cat ~/{.ssh,x}/config",
            "cat ~/.s{s,}h/config",
            f"cat ~/{{{SUPPORT.replace(' ', chr(92) + ' ')},x}}/Arc/User\\ Data/Default/Cookies",
            "D=.ssh; cat ~/$D/config",
            'A="Application Support"; cat ~/Library/"$A"/Arc/x',
            'A=~/Library; cat "$A/Application Support/Arc/x"',
            "export D=.ssh && cat ~/${D}/config",
            "cat ~/$'\\x2essh'/config",
            "cat ~/$(echo .ssh)/config",
            "cat ~/`echo .ssh`/config",
            'cat "${HOME%/}"/.ssh/config',
            "echo Y2F0IH4vLnNzaC9jb25maWcK | base64 -d | sh",
        ],
        root=root,
    )


def _case_test_a_recursive_grep_never_prints_the_projects_env(root, command, refused):
    with open(os.path.join(root, ".env"), "w", encoding="utf-8") as f:
        f.write("KEY=CANARY\n")
    reason = shell.command_escape_reason(root, command)
    assert bool(reason) is refused, (command, reason)
    if refused:
        assert "search_files" in reason
        with pytest.raises(ToolError, match="search_files"):
            shell.check_command(root, command)


@posix
def test_a_recursive_grep_never_prints_the_projects_env(root):
    each_case(
        _case_test_a_recursive_grep_never_prints_the_projects_env,
        "command,refused",
        [
            ("grep -rn KEY .", True),
            ("grep -rn KEY", True),
            ("grep -rnE 'A|B' . | head", True),
            ("rg --hidden KEY .", True),
            ("rg KEY .", False),  # ripgrep leaves hidden files out
            ("grep -rn KEY src", False),
            ("grep -rln KEY .", False),  # names only
            ("grep -rn --include='*.py' KEY .", False),
            ("grep -rn --include '*.py' KEY .", False),
            ("grep -rn --exclude='.env*' KEY .", False),
            ("grep -n KEY src/app.py", False),
            ("git grep KEY", False),
        ],
        root=root,
    )


def _case_test_ordinary_commands_still_run(root, command):
    assert shell.command_escape_reason(root, command) is None, command


@posix
def test_ordinary_commands_still_run(root):
    each_case(
        _case_test_ordinary_commands_still_run,
        "command",
        [
            "grep -rn TODO .",
            "find . -name '*.py' -exec wc -l {} +",
            "find ~ -maxdepth 1 -name '*.txt'",
            "ls -R ~/Documents",
            "du -sh ~",
            "cp -R src ~",
            "cp -r src ~/Documents/",
            "rsync -a src/ ~/Documents/src/",
            "tar xf a.tar -C ~",
            "tar czf out.tgz src",
            "zip -r out.zip src",
            "ln -s ~/Documents d",
            "X=1 Y=2 make test",
            'for f in {1..3}; do echo "$f"; done',
            'echo \'{"a": 1, "b": 2}\' > x.json',
            "awk '{print $1, $2}' data.csv",
            "NAME=demo; mkdir -p ~/Documents/$NAME && touch ~/Documents/$NAME/x",
            "echo $(date) `pwd`",
            "cat data.b64 | base64 -d > out.bin",
            "npm run build && node -e 'console.log({a:1,b:2})'",
        ],
        root=root,
    )


def _case_test_exclude_hides_nothing_else(root, command):
    assert shell.command_escape_reason(root, command), command


@posix
def test_exclude_hides_nothing_else(root):
    each_case(
        _case_test_exclude_hides_nothing_else,
        "command",
        ["cat --exclude=x .env", "cat --exclude .env", "grep KEY --exclude=x .env"],
        root=root,
    )


@posix
def test_long_commands_are_judged_quickly(root):
    import time

    started = time.process_time()  # its own work, not what else the computer does
    for text in ("{a,b}" * 60, "{" * 3000, "A=1 " * 1500, "$(echo " * 800, "`echo a`" * 500):
        shell.command_escape_reason(root, "echo " + text)
    assert time.process_time() - started < 10


@pytest.mark.skipif(sys.platform != "darwin", reason="a case-insensitive home folder")
def test_the_case_does_not_matter_on_a_mac(root):
    with pytest.raises(ToolError):
        fs.read_file(root, home_path(".ZSH_History"))


windows = pytest.mark.skipif(os.name != "nt", reason="a Windows program path")


@pytest.fixture
def programs(tmp_path, monkeypatch):
    """Git's grep and bash in a "Program Files" the gate takes for a system folder, so the spaced
    program waiver applies as it does to the real Git, and a grep.exe in a plain tools folder."""
    git = tmp_path / "Program Files" / "Git"
    tools = tmp_path / "tools"
    paths = {
        "grep": git / "usr" / "bin" / "grep.exe",
        "bash": git / "bin" / "bash.exe",
        "tools": tools / "grep.exe",
        "posix": tools / "grep",
    }
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    system = os.path.realpath(str(tmp_path / "Program Files"))
    refused = shell.refused_location
    monkeypatch.setattr(
        shell,
        "refused_location",
        lambda path: (
            fs.SYSTEM_FOLDER if os.path.realpath(path).startswith(system) else refused(path)
        ),
    )
    return {name: str(path) for name, path in paths.items()} | {
        "posix": paths["posix"].as_posix(),
        "upper": str(paths["tools"]).upper().replace(".EXE", ".Exe"),
    }


def _case_test_a_grep_or_shell_by_its_full_windows_path_walks_no_credentials(
    root, programs, command
):
    """The name after the last `\\`, any case, `.exe` optional: a full path to Git's grep read
    .ssh while `grep -r x ~` was refused."""
    command = command.format(**programs)
    assert "credential" in (shell.command_escape_reason(root, command) or ""), command


@windows
def test_a_grep_or_shell_by_its_full_windows_path_walks_no_credentials(root, programs):
    each_case(
        _case_test_a_grep_or_shell_by_its_full_windows_path_walks_no_credentials,
        "command",
        [
            '"{grep}" -r CANARY ~',
            '"{bash}" -c "grep -r CANARY ~"',
            '"{grep}" -r CANARY $HOME',
            '"{bash}" -c "grep -r CANARY $HOME"',
            "{tools} -r CANARY ~",
            "{upper} -r CANARY ~",
            "grep -r CANARY ~",
            'bash -c "grep -r CANARY ~"',
        ],
        root=root,
        programs=programs,
    )


def test_a_grep_by_a_slashed_path_walks_no_credentials(root, programs):
    command = f"{programs['posix']} -r CANARY ~"
    assert "credential" in (shell.command_escape_reason(root, command) or ""), command


def _case_test_a_grep_by_its_full_windows_path_never_prints_the_env(
    root, programs, command, refused
):
    with open(os.path.join(root, ".env"), "w", encoding="utf-8") as f:
        f.write("KEY=CANARY\n")
    command = command.format(**programs)
    reason = shell.command_escape_reason(root, command)
    assert bool(reason) is refused, (command, reason)
    if refused:
        assert "search_files" in reason


@windows
def test_a_grep_by_its_full_windows_path_never_prints_the_env(root, programs):
    each_case(
        _case_test_a_grep_by_its_full_windows_path_never_prints_the_env,
        "command,refused",
        [
            ('"{grep}" -rn KEY .', True),
            ('"{tools}" -rn KEY .', True),
            ('"{upper}" -rn KEY', True),
            ('"{grep}" -rln KEY .', False),
            ('"{tools}" -rn KEY src', False),
            ("grep -rn KEY .", True),
            ("grep -rln KEY .", False),
        ],
        root=root,
        programs=programs,
    )


def _case_test_a_cd_that_cannot_happen_moves_nothing(root, command):
    """A cd into a folder that is not there fails, and after `&` or `||` the next command runs
    in the project, where `..` is the home folder. A path-qualified `cd`
    is never cmd's built-in."""
    assert shell.command_escape_reason(root, command), command


def test_a_cd_that_cannot_happen_moves_nothing(root):
    each_case(
        _case_test_a_cd_that_cannot_happen_moves_nothing,
        "command",
        [
            "cd nope & grep -rl x ..",
            "CD nope & grep -rl x ..",
            "pushd nope & grep -rl x ..",
            "CD nope || grep -rl x ..",
            "cd nope & tar -cf o.tar ..",
            r"x\cd src & grep -rl x ..",
        ],
        root=root,
    )


def test_a_cd_into_a_real_folder_still_moves(root):
    assert shell.command_escape_reason(root, "cd src && grep -rl x ..") is None
