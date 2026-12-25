"""__main__.require_a_key: MinniCode never starts without one of the user's own
keys (NVIDIA first, OpenRouter as overflow). An interactive launch asks for them; a
one-shot or piped run exits 2. A user with only an OpenRouter key is offered NVIDIA
once, ever."""

from types import SimpleNamespace

import pytest

from minni_code.__main__ import require_a_key


def cfg(openrouter="", nvidia="", pinned=False):
    return SimpleNamespace(
        openrouter_api_key=openrouter,
        nvidia_api_key=nvidia,
        provider="openrouter",
        model="poolside/laguna-s-2.1:free",
        provider_pinned=pinned,
    )


def _never(*a):
    raise AssertionError("should not ask")


def test_a_saved_nvidia_key_never_asks():
    c = cfg(nvidia="nvapi-saved")
    require_a_key(c, interactive=True, ask=_never, offer=_never)


def test_an_openrouter_key_alone_is_offered_nvidia_once():
    c = cfg(openrouter="sk-or-saved")
    require_a_key(c, interactive=True, ask=_never, offer=lambda: "nvapi-new", offered=False)
    assert c.nvidia_api_key == "nvapi-new"
    # With both keys NVIDIA leads; OpenRouter is the backup.
    assert (c.provider, c.model) == ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b")
    again = cfg(openrouter="sk-or-saved")
    require_a_key(again, interactive=True, ask=_never, offer=_never, offered=True)
    assert again.provider == "openrouter"


def test_declining_the_offer_keeps_openrouter():
    c = cfg(openrouter="sk-or-saved")
    require_a_key(c, interactive=True, ask=_never, offer=lambda: None, offered=False)
    assert (c.provider, c.nvidia_api_key) == ("openrouter", "")


def test_interactive_without_a_key_asks_and_starts_on_what_was_saved():
    c = cfg()
    require_a_key(c, interactive=True, ask=lambda: {"nvidia": "nvapi-new"})
    assert (c.nvidia_api_key, c.provider, c.model) == (
        "nvapi-new",
        "nvidia",
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
    )
    c = cfg()
    require_a_key(c, interactive=True, ask=lambda: {"openrouter": "sk-or-new"})
    assert (c.openrouter_api_key, c.provider) == ("sk-or-new", "openrouter")


def test_a_pinned_provider_stays_put_when_a_key_is_added():
    c = cfg(pinned=True)
    # Pinned to OpenRouter with no OpenRouter key: that key is asked for too.
    require_a_key(c, interactive=True, ask=lambda: {"nvidia": "nvapi-new"}, ask_pinned=lambda: "or")
    assert c.provider == "openrouter"


def test_interactive_quit_exits_2():
    with pytest.raises(SystemExit) as e:
        require_a_key(cfg(), interactive=True, ask=lambda: {})
    assert e.value.code == 2


def test_one_shot_without_a_key_exits_2_with_the_steps(capsys):
    with pytest.raises(SystemExit) as e:
        require_a_key(cfg(), interactive=False, ask=_never)
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "--nvidia-api-key" in err and "--openrouter-api-key" in err
    assert "build.nvidia.com" in err and "openrouter.ai/settings/keys" in err


def test_one_shot_with_only_openrouter_never_offers():
    c = cfg(openrouter="sk-or-saved")
    require_a_key(c, interactive=False, ask=_never, offer=_never)


# --- a provider picked for the run with no key of its own ------


def _on_claude(provider="nvidia"):
    c = cfg(pinned=True)
    c.provider, c.model, c.use_claude, c.start_provider = (
        provider,
        "moonshotai/kimi",
        True,
        "claude",
    )
    return c


def test_a_pinned_provider_with_no_key_asks_for_that_key():
    c = _on_claude()
    asked = []
    require_a_key(c, interactive=True, ask=_never, ask_pinned=lambda: asked.append(1) or "nv-k")
    assert asked == [1] and c.nvidia_api_key == "nv-k" and c.provider == "nvidia"


def test_going_back_starts_on_what_is_set_up_and_says_so(capsys):
    c = _on_claude()
    require_a_key(c, interactive=True, ask=_never, ask_pinned=lambda: None)
    assert c.provider == "claude"
    assert "No NVIDIA key, so this session starts on Claude instead." in capsys.readouterr().out


def test_a_run_that_cannot_ask_exits_with_the_reason(capsys):
    with pytest.raises(SystemExit) as stop:
        require_a_key(_on_claude("openrouter"), interactive=False, ask=_never, ask_pinned=_never)
    assert stop.value.code == 2
    assert "no OpenRouter key is saved" in capsys.readouterr().err


def test_a_pinned_provider_with_its_key_saved_but_not_read_never_asks():
    c = _on_claude()
    c.nvidia_saved = True
    require_a_key(c, interactive=True, ask=_never, ask_pinned=_never)
    assert c.provider == "nvidia"
