"""A copy or an archive made with a wildcard and read again in the same command: when the command is
judged the copy is not there yet, so the folders the wildcard stands for are looked at."""

import os
import subprocess

import pytest

from minni_code.tools import copies, handed_on, shell

pytestmark = pytest.mark.skipif(os.name == "nt", reason="sh's words and programs")

PRINTS = [
    "cp -R * q; cat q/conf/*",
    "cp -R */ q && find q -type f | xargs cat",
    "mv * q; grep -r k q",
    "rsync -a * q; tail -n +1 q/*/*",
    "tar cf x.tar *; cat x.tar",
    "tar cf x.tar *; cat *.tar",
    "tar czf x.tgz *; zcat < x.tgz",
    "tar czf x.tgz *; gzip -dc x.tgz",
    "tar cf x.tar *; tar xOf x.tar",
    "tar cf x.tar *; python3 -c \"print(open('x.tar').read())\"",
    "tar cf - * > x; cat x",
    "tar cf - * | cat > x; cat x",
    "tar cf - * | tee x > /dev/null; cat x",
    "tar cf - * | split -b 1m - part; cat part*",
    "tar cf - * | gzip > x.gz; gzip -dc x.gz",
    "tar cf - * | xargs -0 echo",
    "tar cf - * | nl",
    "tar cf - * | sh -c 'cat'",
    "tar cf - * >& x; cat x",
    "sh -c 'cp -R * q; cat q/conf/*'",
    "for i in 1 2; do cat q/conf/*; cp -R * q; done",
    'echo "$(tar cf - *)"',
    "cp -R $X/* q; cat q/a",
    "cd $X && cp -R * q; cat q/a",
    "rm -r */; git diff",
    "git rm -rq */; git diff --cached",
    "rm -r */; git checkout -p",
    'cp -R * q; echo "${x:-$(cat q/conf/*)}"',
    "cp -R * q; echo $(<q/conf/b.json)",
    "cp -R * q; alias ls='cat q/conf/*'; ls",
    "cp -R * q; git -c core.pager='cat q/conf/*' branch",
    "cp -R * q; make --eval='x:;cat q/conf/*' x",
    "cp -R {*,x} q; cat q/conf/*",
    'cp -R "$PWD"/* q; cat q/conf/*',
    "C=cp; $C -R * q; cat q/conf/*",
    "eval 'cp -R * q'; cat q/conf/*",
    "sh -c 'cp -R \"$@\" q' _ *; cat q/conf/*",
    "find * -maxdepth 0 -exec cp -R {} q ';'; cat q/conf/*",
    "tar cf x.tar $(echo *); cat x.tar",
    "tar cf x.tar *; tar xf x.tar --to-command=cat",
    "cp -R {src,./*} q; cat q/conf/*",
    "cp -R {src,*/} q; grep -rh k q",
    "tar cf x.tar {src,*}; tar xOf x.tar",
    "bash <<E\ncp -R * q\nE\ncat q/conf/*",
    "bash <<E\ncp -R * q\ncat q/conf/*\nE",
    "bash <<< 'cp -R * q'; cat q/conf/*",
    "cat <<E | sh\ncp -R * q\nE\ncat q/conf/*",
]
QUIET = [
    "cp -R * q",
    "cp -R * q && ls -la q",
    "cp -R src/* q && npm run build && git status",
    "tar czf x.tgz * && ls -la x.tgz && tar tzf x.tgz",
    "tar cf - * | gzip > x.tgz",
    "tar cf - * | (cd /tmp && tar xf -)",
    "rm -rf src/* && cat README.md",
    "rm -rf * && git add -A && git commit -m x",
    "for f in *; do echo $f; done",
    "cp -R src/* q; cat q/app.py",  # nothing in src is a secret
    "cp -R {src,src}/* q; cat q/app.py",
    "bash <<E\ncp -R src/* q\ncat q/app.py\nE",
    "bash <<E\ncp -R * q\nls q\nE",
    "tar cf - --exclude='.env*' --exclude=credentials.json * | tar xOf -",
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "home" / "work"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("X", raising=False)
    for name in ("README.md", "src/app.py", "conf/b.json", "conf/.env", "conf/credentials.json"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("k", encoding="utf-8")
    return root


def test_a_copy_with_a_secret_in_it_is_not_read_in_the_same_command(project):
    """0.26.0 refused `*` for every program that writes, so none of these ran."""
    for command in PRINTS:
        assert shell.command_escape_reason(str(project), command), command
    for command in QUIET:
        assert shell.command_escape_reason(str(project), command) is None, command
    assert "'*' could stand for a secrets file" in shell.command_escape_reason(
        str(project), "cp -R * q; cat q/conf/*"
    )
    for name in (".env", "credentials.json"):
        (project / "conf" / name).unlink()
    unknown = ("$X", "$C")
    for command in PRINTS:
        if not any(name in command for name in unknown):
            assert copies.printed(str(project), command) is None, command


def test_git_prints_what_a_wildcard_put_in_its_index(project):
    """`git add -f c*; git diff --cached`: the whole text of a new file. git says what it takes."""
    root = str(project)
    run = {"cwd": root, "check": True, "capture_output": True}
    subprocess.run(["git", "init", "-q"], **run)
    (project / ".gitignore").write_text(".env\ncredentials.json\n", encoding="utf-8")
    prints = [
        "git add -f c*; git diff --cached",
        "git add --force conf/[a-z]*; git diff --cached",
        "git add -f ?onf && git commit -qm x && git show",
        "cd src && git add -f ../c*; git diff --cached",
    ]
    quiet = [
        "git add -f c*",
        "git add -f c* && git status",
        "git add c*; git diff --cached",  # git leaves out what it ignores
        "git add src/*.py R*; git diff --cached",
        "git add -A; git diff --cached",
    ]
    taken = ["git rm -r --cached c*; git diff --cached", "git rm -rq c*; git diff HEAD"]
    assert [c for c in prints if not shell.command_escape_reason(root, c)] == []
    assert [c for c in quiet + taken if shell.command_escape_reason(root, c)] == []
    subprocess.run(["git", "add", "-f", "conf/.env"], **run)  # now it is one git knows
    assert [c for c in taken if not shell.command_escape_reason(root, c)] == []


def test_a_limit_counts_as_a_secret(project, monkeypatch):
    for name in (".env", "credentials.json"):
        (project / "conf" / name).unlink()
    command = "cp -R * q; cat q/conf/*"
    assert copies.printed(str(project), command) is None
    for module, limit in ((copies, "_MAX_FOUND"), (handed_on, "_EVERY_FOLDER")):
        with monkeypatch.context() as patch:
            patch.setattr(module, limit, 0)
            assert copies.printed(str(project), command) == "*", limit
    os.symlink(
        "../README.md", project / "conf" / "plain"
    )  # what is behind it, its name does not say
    assert copies.printed(str(project), command) == "*"


def test_a_tar_of_a_wildcard_names_the_file_in_it(project):
    root = str(project)
    (project / "conf" / "credentials.json").unlink()
    for command in (
        "tar cf - * | tar xOf -",
        "tar cf - */ | tar xOf -",
        "tar cf - ./* | tar xOf -",
        "tar cf - co* | tar xOf -",
        "tar -c * | cat",
        "tar czf - * | tar xzOf -",
        "tar cf /dev/stdout *",
        "tar cf /dev/fd/1 *",
        "tar cf - * 3>x",
        "tar cf - -C co* . | tar xOf -",
        "tar -C conf -cf - . | tar xOf -",
        "tar -C src/.. -cf - * | tar xOf -",
        "for d in *; do tar cf - $d | tar xOf -; done",
    ):
        reason = shell.command_escape_reason(root, command)
        assert reason and ".env' out of the archive: add --exclude='.env*'" in reason, command
    for command in ("tar cf - src | tar xOf -", "tar cf - sr* | tar xOf -"):
        assert shell.command_escape_reason(root, command) is None, command
