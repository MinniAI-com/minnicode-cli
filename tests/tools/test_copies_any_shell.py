"""A copy with a secret in it, for the shells whose commands are not read part by part."""

from minni_code.tools import copies


def test_the_shells_of_windows_get_the_strict_reading(tmp_path):
    """Their commands are not read part by part, so any other part counts as one that prints."""
    for name in ("src/app.py", "conf/b.json", "conf/credentials.json"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("k", encoding="utf-8")
    root = str(tmp_path)
    for command in (
        "tar cf x.tar * & type x.tar",
        "tar -cf - *",
        "xcopy /s * q & type q\\b.json",
        "Copy-Item * q -Recurse; Get-Content q/b.json",
        "cd sub && copy * q && type q",
        "rd /s /q */ & git diff",
    ):
        assert copies.in_any_shell(root, command), command
    for command in (
        "xcopy /s * q",
        "del /q src\\* && type README.md",
        "Remove-Item * -Recurse; npm run build",
        "xcopy /s src\\* q & type q\\app.py",
        "type README.md",
    ):
        assert copies.in_any_shell(root, command) is None, command
