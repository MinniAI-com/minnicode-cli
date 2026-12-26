"""Where a command's output goes, as sh reads its redirects (tools/shell_text.py)."""

from minni_code.tools.shell_text import parse


def test_where_the_output_goes():
    """(it goes to a file, a redirect writes some file)."""
    for text, to_file, writes in (
        ("cat a", False, False),
        ("cat a > b", True, True),
        ("cat a 1>>b", True, True),
        ("cat a >&b", True, True),
        ("cat a >& b", True, True),
        ("cat a &>b", True, True),
        ("cat a >&2", False, False),
        ("cat a 2>&1", False, False),
        ("cat a >&-", False, False),
        ("cat a >&$X", False, True),  # it may be 1
        ("cat a 2>b", False, True),
        ("cat a 3>b", False, True),
        ("cat a 12>b", False, True),
        ("cat a <> b", False, True),
        ("cat < a", False, False),
        ("cat a <&3", False, False),
        ("cat a > /dev/null", True, False),
        ("cat a 2>/dev/null", False, False),
        ("cat a > /dev/stdout", False, False),
        ("cat a > /dev/fd/1", False, False),
        ("cat a > b 2>&1", True, True),
    ):
        [command] = parse(text)
        assert (command.to_file, command.writes) == (to_file, writes), text
        assert [word[0][1] for word in command.words][:1] == ["cat"], text
