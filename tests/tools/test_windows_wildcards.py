"""On Windows the program gets the wildcard, not the shell: which files it takes in, judged on a
made-up folder. Runs on every OS: the module reads the command, never os.name."""

import os

import pytest

from minni_code.tools import shell, wildcards
from tests.cases import each_case


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "demo"
    for folder in ("src", "conf", "out", "node_modules/x"):
        (root / folder).mkdir(parents=True)
    (root / ".env").write_text("A=FAKE\n")
    (root / "conf" / ".env.local").write_text("A=FAKE\n")
    (root / "node_modules" / "x" / ".env").write_text("A=FAKE\n")
    (root / "notes.txt").write_text("hi\n")
    (root / "keys").mkdir()
    (root / "keys" / "_netrc").write_text("FAKE\n")
    (root / "src" / "a.py").write_text("x = 1\n")
    monkeypatch.setattr(wildcards, "ON", True)
    return str(root)


def ps(text):
    return f'powershell -NoProfile -Command "{text}"'


TAKES_IN = [
    # cmd
    "type *",
    "TYPE *",
    "type *.*",
    "type .\\*",
    "type.\\*",
    "type;*",
    "type notes.txt,*",
    "@type *",
    "ty^pe *",
    'type "*"',
    "type ?env",
    "type keys\\*.*",
    'powershell -c "Write-Output \\"x $(gc *)\\""',
    "type ????",
    "type .env?",
    "type *v",
    "type *.* 2>nul",
    "( type * )",
    "echo x&type *",
    "echo x && type *",
    "type nothing || type *",
    "type %cd%\\*",
    "if not exist x.txt type *",
    'if "a"=="a" type *',
    "if exist notes.txt (type *) else echo no",
    "call cmd /c type *",
    "python -V & powershell gc *",
    "type conf\\*",
    "type c*f\\*",
    "cd conf & type *",
    "cd conf && type *",
    "pushd conf & popd & type *",
    "type * > all.txt",
    "type * | findstr A",
    "echo it's & type *",
    "more *",
    'find "A" *',
    "findstr A *",
    "findstr /i A .\\*",
    'findstr /C:"A" *',
    "findstr /s A *",
    "findstr /si A conf\\*",
    "findstr /d:conf A *",
    "cat *",
    "grep A *",
    "sort *",
    "copy * all.txt",
    "copy * out",
    "copy . all.txt",
    "copy notes.txt+* all.txt",
    "xcopy * out",
    "move * out",
    "ren * *.txt",
    "del *",
    "tar -cf all.tar *",
    "7z a all.zip *",
    "cmd /c type *",
    'cmd /c "type *"',
    "cmd/c type *",
    'cmd /d /s /c "cd conf & type *"',
    "echo type * | cmd",
    "set p=*& call type %p%",
    "if exist notes.txt type *",
    "for %f in (*) do type %f",
    "for %f in (*) do @type %f",
    "for /r %f in (*) do type %f",
    "for /r conf %f in (*) do type %f",
    "for /f %i in ('dir /b') do type %i",
    'for /f "tokens=*" %i in (\'dir /s /b\') do type "%i"',
    'forfiles /c "cmd /c type @file"',
    'forfiles /s /m * /c "cmd /c type @path"',
    "dir /b | findstr /f:/ A",
    # PowerShell
    *[
        ps(text)
        for text in (
            "Get-Content *",
            "get-content -Path *",
            "gc *",
            "gc .\\*",
            "gc *.*",
            "gc '*'",
            "gc notes.txt, *",
            "cat *",
            "type *",
            "g`c *",
            "& gc *",
            "gc conf\\*",
            "cd conf; gc *",
            "$x = gc *; $x",
            "$p = '*'; gc $p",
            "gc -Path * -TotalCount 5",
            "Select-String A *",
            "sls -Pattern A -Path *",
            "sls A *",
            "Copy-Item * out",
            "gci | gc",
            "dir | cat",
            "ls * | Get-Content",
            "Get-ChildItem -Recurse | Get-Content",
            "Get-ChildItem -Recurse -File | Select-String A",
            "gci conf | gc",
            "gci conf -r | sls A",
            "gci | ForEach-Object { Get-Content $_ }",
            "gci | % { gc $_.FullName }",
            "gci | % { [IO.File]::ReadAllText($_.FullName) }",
            "foreach ($f in Get-ChildItem) { Get-Content $f }",
            "foreach ($f in gci -Recurse) { gc $f }",
            "$a = gci; gc $a",
            "$a = gci; foreach ($f in $a) { gc $f }",
            "gc (gci)",
            "gc (gci).FullName",
            "gci | Sort-Object Name | gc",
            "gci | Where-Object { $_.Length -gt 1 } | gc",
            "Write-Output $(gc *)",
            "iex 'gc *'",
            "if ($true) { gc * }",
            "sls A -Path *",
            "sls -Path * A",
            "gc -Path:*",
            "gc (Join-Path . *)",
            "gci -LiteralPath conf | gc",
            "gci -Path conf -Filter *.* | gc",
            "gc $pwd\\*",
            "try { gc * } catch { }",
            "gci -Recurse -Include *.py, .* | sls x",
            "gci | Copy-Item -Destination out",
            "gci | Rename-Item -NewName { $_.Name + '.txt' }",
            "Compress-Archive * all.zip",
        )
    ],
    "powershell gc *",
    "powershell -c gc *",
    'pwsh -NoLogo -ExecutionPolicy Bypass -c "gc *"',
    # Git Bash, told to take dotted names, or handing the pattern to a Windows program
    'bash -c "shopt -s dotglob; cat *"',
    "bash -c \"findstr A '*'\"",
    "bash -c \"cmd /c 'type *'\"",
]
# Beside a .env, these never take it in.
LEAVES_OUT = [
    "dir",
    "dir *",
    "dir /s /b",
    "dir /b *.* | findstr py",
    'dir /s /b | find "a"',
    "dir & type notes.txt",
    "dir /b | sort",
    "if exist notes.txt type notes.txt",
    "type *.txt",
    "type n*",
    "type notes.txt",
    "type src\\*",
    "cd src && type *",
    "pushd src & type *",
    "copy *.txt out",
    "copy src\\* out",
    "copy notes.txt out",
    "copy src out",
    "del *.pyc",
    "del /s *.pyc",
    "findstr /s x *.py",
    'findstr ".*x" notes.txt',
    'findstr "a*" src\\a.py',
    'findstr /s /c:"a * b" src\\*',
    "for %f in (*.py) do type %f",
    "for %f in (*) do echo %f",
    "for /r src %f in (*) do type %f",
    'for /f "tokens=*" %i in (notes.txt) do echo %i',
    'forfiles /m *.txt /c "cmd /c type @file"',
    'forfiles /c "cmd /c echo @file"',
    "xcopy src out /s",
    "echo *",
    'python -c "print(2 * 3)"',
    'python -c "a = 4; b = a * 2; print(a, b)"',
    'node -e "console.log(2 * 3)"',
    'git commit -m "a * b"',
    'git log --format="* %h"',
    "git add *",
    "icacls *",
    "xcopy . out /s",
    "python -m pytest -k *",
    'sqlite3 a.db "SELECT * FROM t"',
    "npm run build",
    *[
        ps(text)
        for text in (
            "Get-ChildItem",
            "Get-ChildItem *",
            "gci -Recurse",
            "gci | Select-Object *",
            "gci | Select-Object Name, Length",
            "gci | Sort-Object Length | Format-Table",
            "gci -Recurse | Measure-Object",
            "(gci).Count",
            "gci | % { $_.Name }",
            "gci | Where-Object { $_.Length -gt 1 }",
            "gc *.txt",
            "gc * -Include *.txt",
            "gc * -Filter *.txt",
            "gc notes.txt | Select-Object -First 3",
            "gci *.py -Recurse | gc",
            "gci -Filter *.py -Recurse | sls x",
            "gci -Recurse -Include *.py,*.txt | sls x",
            "gci -Recurse -Include *.py, *.txt | sls x",
            "gci . *.py -Recurse | sls x",
            "gci src | gc",
            "gci src -Recurse | sls x",
            "$n = (gci).Count; gc notes.txt",
            "$x = 2 * 3; $x",
            "Get-Process *",
            "Get-Command *",
            "Write-Host 'a * b'",
        )
    ],
    "powershell -File build.ps1 *",
    # sh leaves dotted names out
    'bash -c "cat *"',
    '"C:\\Program Files\\Git\\bin\\bash.exe" -c "cat *"',
    "bash -c 'grep x *'",
]


def _taken(command, project):
    found = wildcards.taken_in(project, command)
    assert found, command
    assert ".env" in found[1] or "_netrc" in found[1]


def _left(command, project):
    assert wildcards.taken_in(project, command) is None


def _left_without(command, project):
    os.remove(os.path.join(project, ".env"))
    os.remove(os.path.join(project, "conf", ".env.local"))
    os.remove(os.path.join(project, "keys", "_netrc"))
    assert wildcards.taken_in(project, command) is None


def test_a_wildcard_that_takes_in_a_secrets_file_is_found(project):
    each_case(_taken, "command", TAKES_IN, project=project)


def test_everything_else_beside_one_still_runs(project):
    each_case(_left, "command", LEAVES_OUT, project=project)


def test_with_no_such_file_nothing_changes(project):
    each_case(_left_without, "command", TAKES_IN + LEAVES_OUT, project=project)


def test_the_refusal_says_what_to_do_instead(project):
    with pytest.raises(shell.ToolError) as refused:
        shell.check_command(project, "type *")
    assert "'.env'" in str(refused.value) and "search_files" in str(refused.value)


def test_a_short_name_counts(project, monkeypatch):
    """cmd matches a file's short name too: ENV~1 for .env. A real Windows disk gives it one."""
    monkeypatch.setattr(wildcards, "_short_name", lambda path: "")
    assert wildcards.taken_in(project, "type e*") is None
    monkeypatch.setattr(wildcards, "_short_name", lambda path: "ENV~1")
    assert wildcards.taken_in(project, "type e*")


def test_only_windows_is_judged_this_way(project, monkeypatch):
    monkeypatch.setattr(wildcards, "ON", False)
    assert shell.command_escape_reason(project, "type *") is None
