"""What takes a key out of a text (safety/redact.py): every name in it, not only the first, and no
cut that leaves half a key, which nothing knows as a key any more."""

import time

import pytest

from minni_code.engine import compaction
from minni_code.mcp import tools as mcp_tools
from minni_code.safety import redact
from minni_code.tools import shell, testing

ONE, TWO = "Hidden-one-1234567", "Hidden-two-7654321"
TWICE = [
    '{"token": "%s"},{"token": "%s"}',
    '{"token":"%s"},{"token":"%s"}',
    '{"a":{"password": "%s"},"b":{"secret": "%s"}}',
    r"{\"token\": \"%s\", \"secret\": \"%s\"}",
    "token=%s,password= %s",
    "api_key: %s\napi-key: %s",
    "auth=`%s` secret='%s'",
    'token=x,password="my %s and %s" y',
    "https://sam:%s@h/x https://ann:%s@h/y",
    'secret=a"b token= "%s" password=%s',
]


def test_every_value_behind_a_name_is_taken_out():
    left = [t for t in TWICE if "Hidden" in redact.clean_output(t % (ONE, TWO))]
    assert left == []


def test_what_stands_beside_a_value_stays():
    line = f'{{"name": "app", "token": "{ONE}", "port": 3000}}'
    assert redact.clean_output(line) == '{"name": "app", "token": [redacted], "port": 3000}'
    assert redact.clean_output("12 tokens used, author: Sam") == "12 tokens used, author: Sam"


@pytest.mark.parametrize(
    "piece", ['token="', "token=a", "token=\"token='", '"token": "a",', "://a:b"]
)
def test_a_long_line_of_names_takes_no_time(piece):
    text = piece * 20_000
    start = time.perf_counter()
    redact.redact(text)
    assert (
        time.perf_counter() - start < 3
    )  # about 0.05 s, and 7 s when each name read on to the end


KEYS = [
    ("sk-or-v1-" + "a1B2c3D4" * 5, "a1B2c3D4"),
    (f'{{"token":"{ONE}{TWO}"}}', ONE[-8:]),
    (f'password="{ONE}, {TWO};x"', TWO[:8]),
    (f"https://sam:{ONE}@example.com/x", ONE[:8]),
]


def _cuts():
    """(where, a way to cut): what the model, a helper or a report gets of a long text."""
    yield "a command's output", shell._truncate_output
    yield "an MCP result", lambda t: mcp_tools.fence_result("x", t, False)
    yield "the tests", lambda t: testing.summarize_output(f"E   {t}\n=== 1 failed in 1s ===", 1)
    yield "a summary", lambda t: compaction._flatten_for_summary([{"role": "tool", "content": t}])


def test_no_cut_leaves_half_a_key():
    sizes = {
        "a command's output": [shell.HEAD_OUTPUT_CHARS],
        "an MCP result": [mcp_tools.RESULT_MAX_CHARS],
        "the tests": [testing.MAX_CHARS],
        "a summary": [compaction.SUMMARY_TOOL_RESULT_CHARS],
    }
    left = []
    for where, cut in _cuts():
        for held, piece in KEYS:
            for size in sizes[where]:
                for at in range(size - len(held) - 60, size + 4):
                    shown = cut("w " * (at // 2) + held + " x" * 500)
                    if piece in redact.redact(shown):
                        left.append((where, held, at))
                        break
    assert left == []


def test_the_end_of_a_long_output_does_not_start_inside_a_key():
    tail = shell.MAX_OUTPUT_CHARS - shell.HEAD_OUTPUT_CHARS
    for held, piece in KEYS:
        for after in range(tail - len(held) - 2, tail + 2):
            shown = shell._truncate_output("w " * 4000 + held + (" x" * tail)[:after])
            assert piece not in redact.redact(shown), (held, after)
