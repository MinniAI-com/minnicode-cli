"""Switching providers mid-session: a provider whose key is already saved
is switched to without asking for the key again; the status line shows the model, so no
line is printed after a switch."""

import io

from rich.console import Console

from minni_code.cli import onboarding, settings, ui
from minni_code.core.config import DEFAULT_MODELS
from minni_code.engine import agent
from tests.cli.test_settings import scripted, state  # noqa: F401 (the shared fixture)


def _no_key_prompt(monkeypatch):
    asked = []
    for name in ("ask_for_nvidia_key", "ask_for_openrouter_key"):
        monkeypatch.setattr(onboarding, name, lambda *a, n=name, **k: asked.append(n) or "new-key")
    return asked


def test_a_saved_nvidia_key_switches_without_asking_for_it(state, monkeypatch):  # noqa: F811
    asked = _no_key_prompt(monkeypatch)
    state.cfg.nvidia_api_key = "nvapi-saved-1234"
    state.cfg.provider, state.cfg.model = "claude", "sonnet"
    choose = scripted(["use"])
    settings._set_nvidia_key(state, choose, scripted([]))
    assert asked == []
    assert (state.cfg.provider, state.cfg.model) == ("nvidia", DEFAULT_MODELS["nvidia"])
    assert [c[0] for c in choose.calls] == ["NVIDIA key"]


def test_a_saved_openrouter_key_switches_without_asking_for_it(state, monkeypatch):  # noqa: F811
    asked = _no_key_prompt(monkeypatch)
    state.cfg.openrouter_api_key = "sk-or-saved-1234"
    settings._set_openrouter_key(state, scripted(["use"]), scripted([]))
    assert asked == []
    assert state.cfg.provider == "openrouter"


def test_replace_still_asks_for_a_new_key(state, monkeypatch):  # noqa: F811
    asked = _no_key_prompt(monkeypatch)
    state.cfg.nvidia_api_key = "nvapi-saved-1234"
    monkeypatch.setattr(state.client, "set_nvidia_api_key", lambda k: None, raising=False)
    settings._set_nvidia_key(state, scripted(["replace", "no"]), scripted([]))
    assert asked == ["ask_for_nvidia_key"]


def test_back_changes_nothing(state, monkeypatch):  # noqa: F811
    asked = _no_key_prompt(monkeypatch)
    state.cfg.nvidia_api_key = "nvapi-saved-1234"
    state.cfg.provider, state.cfg.model = "claude", "sonnet"
    settings._set_nvidia_key(state, scripted(["back"]), scripted([]))
    assert asked == [] and (state.cfg.provider, state.cfg.model) == ("claude", "sonnet")


def test_without_a_saved_key_the_row_asks_for_one(state, monkeypatch):  # noqa: F811
    asked = _no_key_prompt(monkeypatch)
    state.cfg.nvidia_api_key = ""
    monkeypatch.setattr(state.client, "set_nvidia_api_key", lambda k: None, raising=False)
    choose = scripted(["no"])
    settings._set_nvidia_key(state, choose, scripted([]))
    assert asked == ["ask_for_nvidia_key"]
    assert "NVIDIA key" not in [c[0] for c in choose.calls]


def _console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=120), buf


def test_the_banner_names_the_folder_once_and_leaves_the_model_to_the_status_line(tmp_path):
    # The folder was printed twice at start. And the banner's model line went stale after
    # /settings and repeated the status line, which shows the model live, and so did the
    # "<root> | <model>" line printed after a switch.
    # A short folder: the banner cuts a long path to fit its column, and a machine's own temp
    # folder (tmp_path) can be long enough to be cut, so the full path would not be found.
    root = tmp_path.anchor + "proj"
    console, buf = _console()
    ui.print_banner(console, "nvidia", "nvidia/x", root)
    out = buf.getvalue()
    assert out.count(root) == 1 and "nvidia/x" not in out
    assert "shift+tab" not in out  # the status line says it
    assert not hasattr(ui, "print_route_line") and not hasattr(agent, "show_route_change")
    status = "".join(t for _, t in ui.status_bar_text("nvidia", "nvidia/y", folder="proj"))
    assert ui.model_status("nvidia", "nvidia/y") + " | proj" in status  # "<model> · NVIDIA"
