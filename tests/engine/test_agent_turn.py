"""run_turn(): Ctrl+C cancels one turn, model-retired errors get a hint."""

import io

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine.agent import run_turn
from minni_code.llm.client import BackendError
from minni_code.safety import AutoApprove


def _console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=200), buf


def _cfg(root, model=None) -> Config:
    return Config(provider="nvidia", model=model, root=str(root))


class _InterruptingClient:
    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        yield ("text", "thinking...")
        raise KeyboardInterrupt


class _ModelGoneClient:
    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        raise BackendError(
            "Backend error 503: nvidia provider error: Error code: 404 - model not found"
        )
        yield  # pragma: no cover


class _FineClient:
    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": "ok", "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 5, "output_tokens": 1},
            },
        )


def test_ctrl_c_mid_turn_keeps_the_request_and_the_session(tmp_path):
    console, buf = _console()
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}

    run_turn(
        console, _cfg(tmp_path), _InterruptingClient(), AutoApprove(), messages, usage, "do it"
    )

    assert [m["role"] for m in messages] == ["system", "user", "assistant"]
    assert messages[1]["content"] == "do it"
    assert "stopped with Ctrl+C" in buf.getvalue()


def test_model_gone_error_prints_hint(tmp_path):
    console, buf = _console()
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}

    run_turn(
        console,
        _cfg(tmp_path, model="old-model"),
        _ModelGoneClient(),
        AutoApprove(),
        messages,
        usage,
        "hi",
    )

    out = buf.getvalue()
    assert "Hint:" in out and "/models" in out and "old-model" in out
    assert messages == [{"role": "system", "content": "s"}]


def test_normal_turn_accumulates_usage(tmp_path):
    console, _ = _console()
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}

    run_turn(console, _cfg(tmp_path), _FineClient(), AutoApprove(), messages, usage, "hi")

    assert usage == {"input_tokens": 5, "output_tokens": 1}
    assert [m["role"] for m in messages] == ["system", "user", "assistant"]
