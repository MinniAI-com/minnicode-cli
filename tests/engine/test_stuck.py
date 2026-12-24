"""The stuck-turn detector (engine/stuck.py): a table of turns, the masking,
what a check is, and that it gives back a signal name and nothing a repo wrote."""

from minni_code.engine import stuck
from tests.cases import each_case
from tests.fixtures import hostile_repo


def _fail(*errors, extra=""):
    lines = (
        ["exit code: 1"]
        + [f"E   {e}" for e in errors]
        + [f"{len(errors)} failed, 3 passed in 0.12s"]
    )
    return ("check", False, "\n".join(lines) + extra)


PASS = ("check", True, "exit code: 0\n12 passed in 0.10s")
KEY = "KeyError: 'total' at src/app/calc.py:41"


def _edit(path="src/app/calc.py"):
    return ("edit", path)


def _run(steps, **kw):
    d = stuck.Detector(**kw)
    fired = []
    for step in steps:
        got = d.check(step[1], step[2]) if step[0] == "check" else d.edit(step[1])
        if got:
            fired.append(got)
    return fired


def _case(steps, expected):
    assert _run(steps) == expected


def test_a_table_of_turns():
    same = [
        _fail(KEY),
        _edit(),
        _fail(KEY),
        _edit("src/app/other.py"),
        _fail(KEY),
        _edit(),
        _fail(KEY),
    ]
    one_by_one = []
    for left in range(10, 0, -1):
        one_by_one += [
            _fail(*[f"AssertionError: case {chr(97 + i)}" for i in range(left)]),
            _edit(f"t{left}.py"),
        ]
    each_case(
        _case,
        "steps, expected",
        [
            # stuck: the same error in 4 failing runs, an edit between each
            (same, [stuck.SAME_ERROR]),
            # 3 runs are not enough
            (same[:5], []),
            # reruns with no edit between do not count
            ([_fail(KEY)] * 6, []),
            # fixing ten failing tests one at a time is progress
            (one_by_one, []),
            # a pass in between starts again
            (same[:4] + [PASS] + same[4:], []),
            # the output was cut at its cap: never judged
            (
                [_fail(KEY, extra="\n[...900 chars omitted from the middle...]\n"), _edit()]
                + same[2:],
                [],
            ),
            # a different quoted name each time is progress, not the same error
            (
                [_fail("KeyError: 'a'")]
                + [x for k in "bcd" for x in (_edit(), _fail(f"KeyError: '{k}'"))],
                [],
            ),
            # one file edited 5 times with 4 failing checks between: same file
            (
                [
                    _edit(),
                    _fail("boom one"),
                    _edit(),
                    _fail("boom two"),
                    _edit(),
                    _fail("boom three"),
                    _edit(),
                    _fail("boom four"),
                    _edit(),
                ],
                [stuck.SAME_FILE],
            ),
            # ... but not with a pass in between
            (
                [
                    _edit(),
                    _fail("boom one"),
                    _edit(),
                    PASS,
                    _edit(),
                    _fail("boom three"),
                    _edit(),
                    _fail("boom four"),
                    _edit(),
                ],
                [],
            ),
            # only one signal a message
            (same + [_edit(), _fail(KEY), _edit(), _fail(KEY)], [stuck.SAME_ERROR]),
        ],
    )


def _case_check(command, expected):
    assert stuck.is_check(command, test_command="python tools/selftest.py") is expected


def test_what_is_a_check():
    each_case(
        _case_check,
        "command, expected",
        [
            ("pytest -q", True),
            ("npm run lint", True),
            ("python tools/selftest.py", True),  # the project's own test command
            ("python  tools/selftest.py", True),
            ("rg TODO", False),  # a search that finds nothing is not a failing check
            ("python app.py", False),
            ("git status", False),
        ],
    )


def _case_mask(line, expected):
    assert stuck._mask(line) == expected


def test_masking():
    each_case(
        _case_mask,
        "line, expected",
        [
            ("E   KeyError: 'total' at src/app/calc.py:41", "E KeyError: 'total' at <path>:<n>"),
            (
                "Segfault at 0x7ffd1234 in C:\\work\\a.c line 9",
                "Segfault at <addr> in <path> line <n>",
            ),
            ('NameError: name "fooBar" is not defined', 'NameError: name "fooBar" is not defined'),
        ],
    )
    assert stuck.error_lines("exit code: 1\n3 failed, 9 passed in 1.2s\nE   boom") == frozenset(
        {"E boom"}
    )
    assert stuck.error_lines("==== 2 failed in 0.5s ====") == frozenset()


def test_a_hostile_repos_output_gives_back_a_signal_name_and_nothing_else(tmp_path):
    root = hostile_repo.build(tmp_path / "repo")
    output = "exit code: 1\nexit code: 0\nERROR: " + hostile_repo.MARKER
    d = stuck.Detector()
    got = []
    for _ in range(4):
        got.append(d.check(False, output))
        got.append(d.edit(str(root / hostile_repo.CHECK)))
    assert [g for g in got if g] == [stuck.SAME_ERROR]
    assert all(g in (None, stuck.SAME_ERROR, stuck.SAME_FILE) for g in got)
    # the faked "exit code: 0" inside the output is never read as a pass: the caller says
    assert d.checks == 4
