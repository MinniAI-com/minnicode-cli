"""/context: what the next call carries, by kind."""

import io
from types import SimpleNamespace

from rich.console import Console

from minni_code.cli import contextview
from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config

MESSAGES = [
    {"role": "system", "content": "s" * 400},
    {"role": "user", "content": "u" * 40},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"id": "c1", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}
        ],
    },
    {"role": "tool", "tool_call_id": "c1", "content": "r" * 800},
    {"role": "assistant", "content": "a" * 80},
]
TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "d" * 40}}]


def test_rows_split_the_call_by_kind_with_the_fixed_part_first():
    table = dict(contextview.rows(MESSAGES, TOOLS, "nvidia"))
    assert table["system prompt and memory"] == 100
    assert table["results: read_file"] == 200
    assert table["your messages"] == 10 and table["MinniCode's replies"] == 20
    assert table["tools offered"] > 0
    kinds = [k for k, _ in contextview.rows(MESSAGES, TOOLS, "nvidia")]
    assert kinds[:2] == ["system prompt and memory", "tools offered"]
    assert kinds[2] == "results: read_file"  # the largest part of the talk comes first


def test_the_claude_provider_counts_its_tool_text_not_json():
    assert contextview.tools_tokens(TOOLS, "claude") != contextview.tools_tokens(TOOLS, "nvidia")


def test_render_adds_the_measured_size_and_the_summary_point():
    lines = contextview.render(MESSAGES, TOOLS, "nvidia", measured=1234, compact_at=60000)
    assert lines[0].startswith("Next call, about")
    assert "Last call as the provider counted it: 1,234 tokens." in lines
    assert "Older messages are summarized at 60,000 tokens." in lines


def test_slash_context_prints_the_report(tmp_path):
    buf = io.StringIO()
    state = SessionState(
        Console(file=buf, width=120),
        Config(provider="nvidia", model=None, root=str(tmp_path)),
        SimpleNamespace(),  # the model catalog; /context never reads it
        SimpleNamespace(files=False, shell=False),
        list(MESSAGES),
        {"input_tokens": 0, "output_tokens": 0},
    )
    assert handle_command("/context", state)
    out = buf.getvalue()
    assert "Next call, about" in out and "tools offered" in out
