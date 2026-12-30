"""A child agent's own commands get no way to sign in anywhere, whatever their spelling: git has no
credential helper, no prompt and no ssh; gh has no token and no config."""

import ntpath
import os
import re
import sys
import types

import pytest

from minni_code.safety import child_marks
from minni_code.safety import child_rules as rules
from minni_code.tools import shell, shell_text
from tests import child_env


@pytest.fixture(autouse=True)
def sealed_home(monkeypatch, tmp_path):
    """Every test here gets a scratch home and a fresh empty home, so the safe git keys are
    never read from the real user's config (it is built once per process)."""
    home = tmp_path / "sealed-home"
    home.mkdir()
    seal(monkeypatch, home)
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(rules, "_EMPTY_HOME", None)


def seal(monkeypatch, home):
    """git for Windows finds the home as HOME, else HOMEDRIVE + HOMEPATH: all point here."""
    drive, rest = os.path.splitdrive(str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOMEDRIVE", drive)
    monkeypatch.setenv("HOMEPATH", rest)


def test_a_childs_tool_env_blocks_credentials(monkeypatch):
    monkeypatch.setenv(child_env.CHILD, "f1")
    monkeypatch.setenv("GIT_ASKPASS", "/bin/askpass")
    monkeypatch.setenv("SSH_ASKPASS", "/bin/askpass")
    env = shell.child_env()
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    count = int(env["GIT_CONFIG_COUNT"])
    pairs = {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(count)}
    assert pairs["credential.helper"] == ""
    assert pairs["core.sshCommand"] == "false"
    assert env["GIT_SSH_COMMAND"] == "false"
    assert env["GH_TOKEN"] == "" and env["GITHUB_TOKEN"] == ""
    assert os.path.isdir(env["GH_CONFIG_DIR"]) and not os.listdir(env["GH_CONFIG_DIR"])
    assert env["GIT_ASKPASS"] == "" and env["SSH_ASKPASS"] == ""


def test_outside_a_plan_the_tool_env_is_unchanged(monkeypatch):
    monkeypatch.delenv(child_env.CHILD, raising=False)
    monkeypatch.setenv("GIT_ASKPASS", "/bin/askpass")
    env = shell.child_env()
    assert env["GIT_ASKPASS"] == "/bin/askpass"
    for name in ("GIT_TERMINAL_PROMPT", "GH_CONFIG_DIR", "GIT_SSH_COMMAND"):
        assert name not in env or env[name] == os.environ.get(name)


def test_a_childs_git_extra_header_is_reset(monkeypatch):
    monkeypatch.setenv(child_env.CHILD, "f1")
    env = shell.child_env()
    count = int(env["GIT_CONFIG_COUNT"])
    pairs = {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(count)}
    assert pairs["http.extraHeader"] == ""


def test_a_childs_commands_find_no_netrc_but_keep_the_users_gitconfig(monkeypatch, tmp_path):
    # A closed gap: git and curl read ~/.netrc (and _netrc on Windows) on their own, and pip, uv
    # and requests read it or NETRC, so a token there used to reach a child's commands although
    # everything else was blocked. Now a child finds an empty one.
    import subprocess

    home = tmp_path / "home"
    home.mkdir()
    for name in (".netrc", "_netrc"):
        (home / name).write_text("machine github.com login x password SECRET-TOKEN\n")
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Real Person\n"
        '[credential "https://github.com"]\n\thelper = store\n'
        '[url "https://x:SECRET-TOKEN@github.com/"]\n\tinsteadOf = https://github.com/\n'
    )
    monkeypatch.setenv(child_env.CHILD, "f1")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    env = shell.child_env()
    for name in ("HOME", "CURL_HOME"):
        assert os.path.isdir(env[name]) and os.path.realpath(env[name]) != os.path.realpath(home)
        assert not {".netrc", "_netrc"} & set(os.listdir(env[name]))
    assert os.path.isfile(env["NETRC"]) and os.path.getsize(env["NETRC"]) == 0
    # The user's own git settings (line endings, name) still apply to the child's git.
    got = subprocess.run(
        ["git", "config", "--global", "--get", "user.name"],
        env=env,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert got.stdout.strip() == "Real Person"
    # Only the safe keys came along: no URL-scoped helper and no
    # address with a token in it, which credential.helper="" alone would not stop.
    copied = open(env["GIT_CONFIG_GLOBAL"], encoding="utf-8").read()
    assert "SECRET-TOKEN" not in copied and "helper" not in copied and "insteadOf" not in copied


def test_outside_a_plan_home_and_netrc_are_left_alone(monkeypatch, tmp_path):
    monkeypatch.delenv(child_env.CHILD, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NETRC", raising=False)
    env = shell.child_env()
    assert env["HOME"] == str(tmp_path) and "NETRC" not in env


def _profile_without_home(monkeypatch, tmp_path):
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "_netrc").write_text("machine github.com login x password SECRET-TOKEN\n")
    (profile / ".gitconfig").write_text("[user]\n\tname = Real Person\n")
    monkeypatch.setenv(child_env.CHILD, "f1")
    seal(monkeypatch, profile)
    monkeypatch.delenv("HOME", raising=False)
    return profile


def test_on_windows_a_profile_netrc_is_not_read_when_home_is_unset(monkeypatch, tmp_path):
    # HOME is often unset on Windows, where git and curl then read
    # %USERPROFILE%\.netrc and _netrc. The child's HOME and CURL_HOME are set either way;
    # USERPROFILE itself is left as it is.
    profile = _profile_without_home(monkeypatch, tmp_path)
    env = shell.child_env()
    assert env["USERPROFILE"] == str(profile)
    for name in ("HOME", "CURL_HOME"):
        assert not {".netrc", "_netrc"} & set(os.listdir(env[name]))


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="git for Windows finds the user's config through USERPROFILE; git elsewhere reads "
    "only HOME, so with HOME unset the user's own git has no global config either",
)
def test_on_windows_the_profiles_gitconfig_is_kept_when_home_is_unset(monkeypatch, tmp_path):
    _profile_without_home(monkeypatch, tmp_path)
    env = shell.child_env()
    assert "Real Person" in open(env["GIT_CONFIG_GLOBAL"], encoding="utf-8").read()


def test_a_childs_usual_commands_still_run_with_the_empty_home(monkeypatch, tmp_path):
    # The proof asked for: git commit on its branch, pytest and npm test, in the child's env.
    import shutil
    import subprocess

    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = Real Person\n\temail = real@example.com\n")
    monkeypatch.setenv(child_env.CHILD, "f1")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    env = shell.child_env()
    work = tmp_path / "work"
    work.mkdir()

    def run(*argv):
        done = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True)
        assert done.returncode == 0, (argv, done.stdout, done.stderr)
        return done.stdout

    run("git", "init", "-q", "-b", "main")
    run("git", "checkout", "-q", "-b", "task/t")
    (work / "test_one.py").write_text("def test_one():\n    assert 1 + 1 == 2\n")
    run("git", "add", "test_one.py")
    run("git", "commit", "-q", "-m", "a task's work")
    assert "Real Person" in run("git", "log", "-1", "--format=%an")
    assert "1 passed" in run(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")
    npm = shutil.which("npm")
    if npm is None:
        pytest.skip("npm is not installed here")
    (work / "package.json").write_text(
        '{"name": "t", "version": "1.0.0", "scripts": {"test": "node -e \\"process.exit(0)\\""}}'
    )
    run(npm, "test", "--silent")


TOOL_HOMES = (
    "CARGO_HOME",
    "RUSTUP_HOME",
    "GOPATH",
    "GOMODCACHE",
    "XDG_CACHE_HOME",
    "npm_config_cache",
    "PIP_CACHE_DIR",
    "UV_CACHE_DIR",
    "NVM_DIR",
    "PYENV_ROOT",
    "VOLTA_HOME",
)


def test_on_linux_caches_and_tool_homes_stay_under_the_real_home():
    # An empty HOME would refetch cargo, go and pip caches on every
    # command and lose nvm, pyenv and volta shims, so each keeps its usual place under ~.
    home = "/home/dev"
    got = rules.tool_homes(home, posix=True, mac=False, env={})
    assert set(got) == set(TOOL_HOMES)
    assert got["CARGO_HOME"] != os.path.join(home, ".cargo")
    assert got["GOMODCACHE"] == os.path.join(home, "go", "pkg", "mod")
    assert got["PIP_CACHE_DIR"] == os.path.join(home, ".cache", "pip")
    assert got["UV_CACHE_DIR"] == os.path.join(home, ".cache", "uv")
    assert got["NVM_DIR"] == os.path.join(home, ".nvm")


def test_on_macos_pip_keeps_its_library_cache():
    got = rules.tool_homes("/Users/dev", posix=True, mac=True, env={})
    assert got["PIP_CACHE_DIR"] == os.path.join("/Users/dev", "Library", "Caches", "pip")
    assert got["UV_CACHE_DIR"] == os.path.join("/Users/dev", ".cache", "uv")


def test_a_users_own_tool_settings_are_kept_and_followed():
    env = {"GOPATH": "/work/go", "XDG_CACHE_HOME": "/fast/cache", "CARGO_HOME": "/opt/cargo"}
    got = rules.tool_homes("/home/dev", posix=True, mac=False, env=env)
    assert "CARGO_HOME" not in got and "GOPATH" not in got and "XDG_CACHE_HOME" not in got
    assert got["GOMODCACHE"] == os.path.join("/work/go", "pkg", "mod")
    assert got["PIP_CACHE_DIR"] == os.path.join("/fast/cache", "pip")


def test_on_windows_no_tool_home_is_set():
    # There these tools use USERPROFILE and LOCALAPPDATA, which a child keeps.
    assert rules.tool_homes(r"C:\Users\dev", posix=False, mac=False, env={}) == {}


def test_a_childs_env_carries_the_tool_homes_on_posix(monkeypatch, tmp_path):
    monkeypatch.setenv(child_env.CHILD, "f1")
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in TOOL_HOMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(rules, "_POSIX", True)
    monkeypatch.setattr(rules, "_MAC", False)
    env = rules.tool_env(dict(os.environ))
    assert env["HOME"] != str(tmp_path)
    assert env["CARGO_HOME"] != os.path.join(str(tmp_path), ".cargo")
    assert env["PYENV_ROOT"] == os.path.join(str(tmp_path), ".pyenv")


def test_a_childs_cargo_home_keeps_the_caches_but_not_the_tokens(tmp_path, monkeypatch):
    # ~/.cargo holds credentials.toml and config.toml.
    real = tmp_path / "home" / ".cargo"
    (real / "registry" / "cache").mkdir(parents=True)
    (real / "credentials.toml").write_text('[registry]\ntoken = "SECRET-TOKEN"\n')
    (real / "config.toml").write_text('[registries.x]\ntoken = "SECRET-TOKEN"\n')
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(rules, "_EMPTY_HOME", str(empty))
    own = rules.tool_homes(str(tmp_path / "home"), posix=True, mac=False, env={})["CARGO_HOME"]
    assert os.path.realpath(own) != os.path.realpath(real)
    assert not {"credentials.toml", "config.toml", "credentials"} & set(os.listdir(own))
    link = os.path.join(own, "registry")
    if not os.path.lexists(link):
        pytest.skip("this machine cannot make symlinks (the cache is refetched, nothing leaks)")
    assert os.path.isdir(os.path.join(link, "cache"))


def test_with_no_empty_home_yet_a_fresh_private_one_is_made(monkeypatch):
    # Never a fixed name in the shared temp folder.
    import tempfile

    monkeypatch.setattr(rules, "_EMPTY_HOME", None)
    own = rules.tool_homes("/home/dev", posix=True, mac=False, env={})["CARGO_HOME"]
    assert os.path.dirname(own) != tempfile.gettempdir()
    assert os.path.basename(os.path.dirname(own)).startswith("minni-child-home-")


def test_a_minnicode_that_a_childs_command_starts_is_a_child_too(monkeypatch, tmp_path):
    """Every MINNI_ variable was taken out of a command, so a child's own `minnicode` was none."""
    ask = tmp_path / "ask.py"
    ask.write_text(
        "from minni_code.core import child_agent as c\n"
        "print(c.is_child(), c.told('TOOLS'), c.told('OUTSIDE'), c.told('MCP'))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in sys.path if p))
    command = f'"{sys.executable}" "{ask}"'
    assert shell.execute(str(tmp_path), command)[1].split() == ["False", "None", "None", "None"]
    monkeypatch.setenv(child_env.CHILD, "f1")
    monkeypatch.setenv(child_env.TOOLS, "read_file")
    monkeypatch.setenv(child_env.OUTSIDE, "1")
    monkeypatch.setenv(child_env.MCP, '{"a": 1}')  # a grant is this child's own
    assert shell.execute(str(tmp_path), command)[1].split() == ["True", "read_file", "1", "None"]


UNMARKED = [
    "env -u {CHILD} minnicode -p x",
    "env --unset={CHILD} minnicode -p x",
    "unset {CHILD}; minnicode -p x",
    "unset A B {CHILD} && minnicode -p x",
    "{TOOLS}=run_shell minnicode -p x",
    "export {OUTSIDE}= && minnicode -p x",
    "env -i PATH=$PATH minnicode -p x",
    "set {CHILD}=& minnicode -p x",
    "Remove-Item Env:{CHILD}; minnicode -p x",
    "Get-ChildItem Env: | Remove-Item; minnicode -p x",
    "env -u{CHILD} minnicode -p x",
    "unset -v {CHILD}",
    "unset ${{!MINNI_*}}; minnicode -p x",
    "X={CHILD}; unset $X; minnicode -p x",
    "for v in $(env | grep MINNI | cut -d= -f1); do unset $v; done; minnicode -p x",
    "for {CHILD} in ''; do minnicode -p x; done",
    "export -n {CHILD}; minnicode -p x",
    "declare +x {CHILD}; minnicode -p x",
    "typeset +x {TOOLS}; minnicode -p x",
    'printf -v {CHILD} ""; minnicode -p x',
    "read {CHILD} </dev/null; minnicode -p x",
    'eval "$X"; minnicode -p x',
    "(exec -c minnicode -p x)",
    "exec -cl /usr/bin/minnicode -p x",
    'env -S "-u {CHILD} minnicode -p x"',
    'env -S"-i minnicode -p x"',
    'env --split-string="-i minnicode" -p x',
    "env - minnicode -p x",
    "env -iv minnicode -p x",
    "env -vi minnicode -p x",
    "env --ignore-env minnicode -p x",
    "time env -i minnicode -p x",
    "env -i sh go.sh",
    'env -i sh -c "minnicode -p x"',
    'sh -c "env -i minnicode -p x"',
    "env -i $(which minnicode) -p x",
    'env -i "minni"code -p x',
    "env -i mi*code -p x",
    "env -i python3 -m minni_code -p x",
    "env -i ./mc -p x",
    "setsid env -i minnicode -p x",
    "find . -maxdepth 0 -exec env -i minnicode -p x \\;",
    "python3 -c \"import subprocess as s; s.run(['minnicode'], env={{}})\"",
    "python3 - <<E\nimport os\nos.environ.pop('{CHILD}')\nE",
    # what these start has an environment of its own
    "tmux new -d 'minnicode -p x'",
    "tmux new -d $(which minnicode)",
    "SHELL=minnicode tmux new -d",
    "screen -dm minnicode -p x",
    "at now <<< 'minnicode -p x'",
    "echo 'minnicode -p x' | at now",
    "(echo 'minnicode -p x') | at now",
    "ssh localhost minnicode -p x",
    "docker run img minnicode",
    "docker run -i img sh <<< 'minnicode -p x'",
    "setsid tmux new -d minnicode",
    "sh -c \"tmux new -d 'minnicode -p x'\"",
    "uv run sh -c 'tmux new -d minnicode'",
    "for m in minnicode; do tmux new -d $m; done",
    "some-new-runner minnicode -p x",
    'cmd /c "some-new-runner minnicode -p x"',
    "powershell -c 'Start-Process minnicode -UseNewEnvironment'",
    "python3 -c \"import os; os.execve('/x/minnicode', ['minnicode'], {{}})\"",
    "uv run python -c \"import os; os.execve('/x/minnicode', ['minnicode'], {{}})\"",
    "node -e \"require('child_process').spawn('minnicode', {{env: {{}}}})\"",
    'python3 -c "import os; os.environ.clear(); from minni_code.cli.main import main; main()"',
    "env -i bash -c './go.sh'",
    "env -i ./make",
]
# Refused to everyone, so a child is told that, not a word about MinniCode.
CHANGES_THE_MACHINE = [
    "sudo -u me minnicode -p x",
    "sudo -u me psql -l",
    "launchctl asuser 501 minnicode -p x",
    "crontab - <<< '* * * * * minnicode -p x'",
    'osascript -e \'tell app "Terminal" to do script "minnicode"\'',
]
ORDINARY = [
    "grep -rn {CHILD} src",
    "minnicode --version",
    "env -i PATH=$PATH make",
    "env -u DEBUG make",
    "python -u app.py",
    "sort -u names.txt",
    "minnicode check lint",
    "cd sub && minnicode --help | head -5",
    "timeout 60 minnicode -p x",
    "DEBUG=1 minnicode -p x",
    "env DEBUG=1 minnicode --version",
    "python3 -m pytest -k {CHILD}",
    "git diff -S{CHILD}",
    "sed -n '/{CHILD}/p' src/a.py",
    "echo ${CHILD}",
    "python3 -c 'import minni_code; print(minni_code.__version__)'",
    "export PATH=$PWD/bin:$PATH && npm test",
    "export $(grep -v '^#' app.cfg | xargs) && npm start",
    "unset DEBUG && npm test",
    "read -r line < notes.txt; echo $line",
    "env | grep PATH",
    "rm -rf build/minni_code* && ls",
    "env -i bash -c 'cd web && npm test'",
    "env -i lsof -i :80",
    "tmux ls",
    "cd /work/minnicode && docker compose up -d",
    "docker build -t minnicode .",
    "docker run --rm -v $PWD:/app -w /app node:22 npm test",
    "for d in minnicode web; do ls $d; done",
    "mkdir minnicode && cp -r src/minni_code minnicode/",
    "uv run ruff check src/minni_code",
    ".venv/bin/python -m pytest -k minnicode",
    "pip3.12 install minnicode",
    "APP=minnicode ./run.sh",
    "ps aux | grep minnicode",
    "curl -s https://example.com/minnicode | jq .version",
    "python3 -c \"import subprocess; subprocess.run(['ls'])\"",
    "cmd /c minnicode --version",
    "Remove-Item -Recurse build/minnicode",
    'Select-String -Path x -Pattern "{CHILD}"',
    'Get-ChildItem -Recurse | Select-String "{CHILD}"',
    "find . -name '*.py' | xargs grep -n '{CHILD}='",
    "grep -rl minni src | xargs grep {CHILD}",
    "signtool verify /pa dist/minnicode.exe",
    "certutil -hashfile dist/minnicode.exe SHA256",
]


def test_a_command_that_plainly_takes_a_childs_marks_off_is_refused(monkeypatch):
    monkeypatch.setenv(child_env.CHILD, "f1")
    names = {part: getattr(child_env, part) for part in ("CHILD", "TOOLS", "OUTSIDE")}
    for command in UNMARKED:
        said = rules.refused("run_shell", {"command": command.format(**names)})
        assert said == rules.MARKS_STAY, command
    for command in CHANGES_THE_MACHINE:
        assert "changes the machine" in rules.refused("run_shell", {"command": command}), command
    for command in ORDINARY:
        assert rules.refused("run_shell", {"command": command.format(**names)}) is None, command


def test_on_windows_a_folder_of_minnicodes_name_is_a_folder_with_its_drive(monkeypatch):
    """`$PWD` is `D:\\work\\minnicode` there: its first colon does not part it."""
    folder = "D:\\work\\minnicode"
    path = types.SimpleNamespace(**vars(ntpath))
    path.isdir = lambda p: ntpath.normpath(p) == folder
    windows = types.SimpleNamespace(**vars(os))
    windows.name, windows.path, windows.getcwd = "nt", path, lambda: folder
    for module in (child_marks, shell, shell_text):
        monkeypatch.setattr(module, "os", windows)
    exe = []
    monkeypatch.setattr("shutil.which", lambda p: p if p in exe else None)
    a_folder = [
        "docker run --rm -v $PWD:/app -w /app node:22 npm test",
        f'docker run --rm -v "{folder}:/app:ro" node:22 npm test',
        f"docker run --rm --mount type=bind,src={folder},dst=/app node:22 npm test",
        "docker run --rm -v D:/work/minnicode:/app node:22 npm test",
        f"wsl --cd {folder} npm test",
    ]
    for command in a_folder:
        assert not child_marks.taken_off(command), command
    for command in (
        "docker run --rm -v $PWD:/app node:22 minnicode -p x",
        "docker run --rm -v D:\\other\\minnicode:/app node:22 npm test",
        "docker run --rm -v D:minnicode:/app node:22 npm test",
        f"wsl {folder}.exe -p x",
    ):
        assert child_marks.taken_off(command), command
    for command in (  # the same names, and a mark is taken off beside them
        "signtool sign /dlib x.dll minnicode & set NAME=& minnicode -p x",
        'Select-String -Path x -Pattern "a"; $env:NAME=""; minnicode -p x',
        "Select-String x $(Remove-Item Env:NAME; minnicode -p x)",
        "find . | xargs env NAME= minnicode",
        "xargs -I% sh -c 'NAME= minnicode %'",
        "echo it's & set NAME=& minnicode -p x",
    ):
        command = command.replace("NAME", child_env.CHILD)
        assert child_marks.taken_off(command), command
    assert not child_marks.taken_off("printf '%s\\n' 'env -i minnicode -p x'")  # one command
    exe.append(folder)  # minnicode.exe is beside the folder
    assert child_marks.taken_off(f"wsl {folder} -p x")


def test_on_windows_a_quoted_folder_with_a_space_stays_one(monkeypatch):
    """Read a second time without its quotes, `"C:\\Users\\Jane Doe\\minnicode:/app"` fell in two,
    and the second half was no folder but MinniCode's name."""
    folder = "C:\\Users\\Jane Doe\\minnicode"
    path = types.SimpleNamespace(**vars(ntpath))
    path.isdir = lambda p: ntpath.normpath(p) == folder
    windows = types.SimpleNamespace(**vars(os))
    windows.name, windows.path, windows.getcwd = "nt", path, lambda: folder
    for module in (child_marks, shell, shell_text):
        monkeypatch.setattr(module, "os", windows)
    monkeypatch.setattr("shutil.which", lambda p: None)
    off = f"set {child_env.CHILD}=& minnicode -p x"
    for command, wanted in {
        f'docker run --rm -v "{folder}:/app" node:22 npm test': False,
        f'docker run --rm -v "{folder}":/app node:22 npm test': False,
        f'docker run --mount "type=bind,source={folder},target=/app" node:22 npm test': False,
        f'docker compose --project-directory "{folder}" up -d': False,
        f'Push-Location "{folder}"; npm test; Pop-Location': False,
        f'docker run -v "{folder}:/app" minnicode -p x': True,
        f'docker run -v "{folder}-other:/app" node:22 npm test': True,
        f'docker run "{folder}\\minnicode" -p x': True,
        f'docker run -v "{folder}:/app" node:22 npm test & {off}': True,
        f'echo "{folder}" & {off}': True,
        f'echo " "{folder}" & {off}': True,
        f'echo it\'s "{folder}" & {off}': True,
        f"echo '\"{folder}\"' & {off}": True,
    }.items():
        assert child_marks.taken_off(command) is wanted, command


# What 0.27.0 refused, in its own words, stays refused: a mark's name set or taken away, or an
# emptied environment with MinniCode behind it, wherever it stands in the command.
REFUSED_IN_0_27 = re.compile(
    r"(?:(?<!\S)-u\s*|--unset[=\s]|\bunset\s+(?:-\w+\s+|\w+\s+)*|\benv:\\?)MINNI_[A-Z]+_"
    r"(?:CHILD|TOOLS|OUTSIDE)\b|\bMINNI_[A-Z]+_(?:CHILD|TOOLS|OUTSIDE)\s*="
    r"|\benv\s+(?:-i|-|--ignore-environment)\s.*minni",
    re.IGNORECASE,
)
OFF = [
    "env -i minnicode",
    "env - minnicode",
    "env --ignore-environment minnicode",
    "env -u {CHILD} minnicode",
    "env --unset={CHILD} minnicode",
    "env {CHILD}= minnicode",
    "{CHILD}= minnicode",
    "unset {CHILD}; minnicode",
    "export {CHILD}=; minnicode",
]
LATER = [
    "C='OFF -p x'; $C",
    "C='OFF -p x'; eval $C",
    "C='OFF -p x'; sh -c \"$C\"",
    "alias m='OFF'\nm -p x",
    "shopt -s expand_aliases\nalias m='OFF'\nm -p x",
    "cat > r.sh <<'E'\nOFF -p x\nE\nsh r.sh",
    "echo 'OFF -p x' > r.sh; sh r.sh",
    "printf '%s\\n' 'OFF -p x' > r.sh && bash r.sh",
    "echo 'OFF -p x' | tee r.sh",
    'echo \'"m": "OFF -p x"\' >> package.json',
    "npm pkg set scripts.m='OFF -p x' && npm run m",
    "PROMPT_COMMAND='OFF -p x' bash -i -c :",
    "PS1='$(OFF -p x)' sh -i",
    "ENV=r.sh; echo 'OFF' > r.sh; sh -i",
    "make -f - <<< $'a:\\n\\tOFF -p x'",
    "git -c alias.m='!OFF -p x' m",
    "git config alias.m '!OFF -p x' && git m",
    "git grep -O'OFF' x",
    "git grep -nO 'OFF' x",
    "git log --output=r.sh --format='OFF'",
    "rg --pre 'OFF' x",
    "sort --compress-program='OFF' a.txt",
    "echo 'OFF' | sort -o r.sh",
    "sed -n '1e OFF' a.txt",
    "echo 'OFF' | sed -n",
    "awk 'BEGIN{system(\"OFF\")}'",
    "echo ${X:=$(OFF)}",
    "echo 'OFF' > >(sh)",
    "echo '--pre=OFF' | xargs rg x",
    "find . -fprintf r.sh 'OFF'",
    "./grep 'OFF' a.txt",
    'grep() { "$@"; }; grep OFF',
    "trap 'OFF' EXIT; ls",
]
ONLY_LOOKS = [
    "grep -rn '{CHILD}=' src",
    "grep -rn 'env -i minnicode' src 2>/dev/null | head -5",
    "rg -n '{CHILD}=' -g '*.py' src | sort -u",
    "git grep -n '{CHILD}='",
    "git --no-pager log -p -S'{CHILD}=' -- src",
    "sed -n '/{CHILD}=/p' src/a.py",
    "find src -name '*.py' -exec grep -n '{CHILD}=' {{}} +",
    "cat src/a.py | grep '{CHILD}=' | wc -l",
    "echo '{CHILD}= is set by MinniCode'",
    "printf '%s\\n' 'env -i minnicode -p x'",
    "if grep -q '{CHILD}=' a.py; then echo yes; fi",
    "for f in a.py b.py; do grep -n '{CHILD}=' $f; done",
]


def test_a_child_gets_nothing_that_0_27_refused_but_a_look(monkeypatch):
    monkeypatch.setenv(child_env.CHILD, "f1")
    names = {part: getattr(child_env, part) for part in ("CHILD", "TOOLS", "OUTSIDE")}
    for way in LATER:
        for off in OFF:
            command = way.replace("OFF", off.format(**names))
            said = rules.refused("run_shell", {"command": command})
            assert said is not None, command
    for command in ONLY_LOOKS:
        command = command.format(**names)
        assert REFUSED_IN_0_27.search(command), command
        assert rules.refused("run_shell", {"command": command}) is None, command
