import os
from types import SimpleNamespace

import pytest

from minni_code.core import config as config_module


def _args(**overrides):
    base = dict(backend_url=None, api_key=None, provider=None, model=None)
    base.update(overrides)
    return SimpleNamespace(**base)


def test_load_config_root_is_the_current_working_directory(monkeypatch, tmp_path):
    # The working root follows cwd, like Claude Code.
    monkeypatch.chdir(tmp_path)
    cfg = config_module.load_config(_args())
    assert cfg.root == os.path.realpath(str(tmp_path))


def test_load_config_refuses_a_refused_root(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_module, "root_is_allowed", lambda root: False)
    with pytest.raises(SystemExit):
        config_module.load_config(_args())


def test_load_config_defaults(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for var in ("MINNI_BACKEND_URL", "MINNI_API_KEY", "MINNI_PROVIDER", "MINNI_MODEL"):
        monkeypatch.delenv(var, raising=False)
    cfg = config_module.load_config(_args())
    # No backend at all: MinniCode calls each provider directly.
    assert not hasattr(cfg, "backend_url") and not hasattr(cfg, "api_key")
    assert cfg.provider == "nvidia"
    assert cfg.model == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert cfg.provider_pinned is False
    assert cfg.openrouter_api_key == ""
    assert cfg.nvidia_api_key == ""


def test_an_nvidia_key_alone_starts_the_session_on_nvidia(monkeypatch, tmp_path):
    # An NVIDIA key alone starts on NVIDIA; MINNI_PROVIDER pins OpenRouter.
    monkeypatch.chdir(tmp_path)
    for var in ("MINNI_PROVIDER", "MINNI_MODEL", "MINNI_NVIDIA_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "nvapi-test")
    cfg = config_module.load_config(_args())
    assert (cfg.provider, cfg.model) == ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b")
    monkeypatch.setenv("MINNI_PROVIDER", "openrouter")
    cfg = config_module.load_config(_args())
    assert (cfg.provider, cfg.model, cfg.provider_pinned) == (
        "openrouter",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        True,
    )


def test_openrouter_api_key_is_user_only(tmp_path, monkeypatch):
    # A project's .minnicode.json must never be able to set this.
    assert "openrouter_api_key" in config_module.USER_ONLY_KEYS


def test_openrouter_api_key_precedence_arg_beats_env_beats_file(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    user_cfg = tmp_path / ".minni_code" / "config.json"
    user_cfg.parent.mkdir(parents=True, exist_ok=True)
    user_cfg.write_text('{"openrouter_api_key": "from-file"}', encoding="utf-8")

    monkeypatch.setenv("MINNI_OPENROUTER_API_KEY", "from-env")
    cfg = config_module.load_config(_args(), user_config_path=user_cfg)
    assert cfg.openrouter_api_key == "from-env"

    cfg = config_module.load_config(_args(openrouter_api_key="from-arg"), user_config_path=user_cfg)
    assert cfg.openrouter_api_key == "from-arg"

    monkeypatch.delenv("MINNI_OPENROUTER_API_KEY", raising=False)
    cfg = config_module.load_config(_args(), user_config_path=user_cfg)
    assert cfg.openrouter_api_key == "from-file"


def test_nvidia_api_key_is_user_only(tmp_path, monkeypatch):
    # A project's .minnicode.json must never be able to set this either.
    assert "nvidia_api_key" in config_module.USER_ONLY_KEYS


def test_nvidia_api_key_precedence_arg_beats_env_beats_file(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    user_cfg = tmp_path / ".minni_code" / "config.json"
    user_cfg.parent.mkdir(parents=True, exist_ok=True)
    user_cfg.write_text('{"nvidia_api_key": "from-file"}', encoding="utf-8")

    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "from-env")
    cfg = config_module.load_config(_args(), user_config_path=user_cfg)
    assert cfg.nvidia_api_key == "from-env"

    cfg = config_module.load_config(_args(nvidia_api_key="from-arg"), user_config_path=user_cfg)
    assert cfg.nvidia_api_key == "from-arg"

    monkeypatch.delenv("MINNI_NVIDIA_API_KEY", raising=False)
    cfg = config_module.load_config(_args(), user_config_path=user_cfg)
    assert cfg.nvidia_api_key == "from-file"


def test_provider_and_model_are_never_read_from_the_user_config_file(monkeypatch, tmp_path):
    # A /settings pick used to persist here and override every future launch. Even a
    # stale value from before that change must be ignored now, so
    # a fresh launch always lands on the free default.
    monkeypatch.chdir(tmp_path)
    user_cfg = tmp_path / ".minni_code" / "config.json"
    user_cfg.parent.mkdir(parents=True, exist_ok=True)
    user_cfg.write_text('{"provider": "nvidia", "model": "some-old-pick"}', encoding="utf-8")
    for var in ("MINNI_PROVIDER", "MINNI_MODEL"):
        monkeypatch.delenv(var, raising=False)

    cfg = config_module.load_config(_args(), user_config_path=user_cfg)
    assert cfg.provider == config_module.DEFAULT_PROVIDER == "nvidia"
    assert cfg.model == config_module.DEFAULT_MODEL_ID == "nvidia/nemotron-3.5-super-vl-120b-a12b"


def test_a_project_file_cannot_pin_provider_or_model(monkeypatch, tmp_path, capsys):
    # A committed .minnicode.json no longer chooses a provider or model: a
    # cloned repo could move a user who chose a local model or Claude onto the cloud. The
    # user's own choice wins and the project's wish is only mentioned.
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".minnicode.json").write_text(
        '{"provider": "nvidia", "model": "some-project-model"}', encoding="utf-8"
    )
    cfg = config_module.load_config(_args())
    assert cfg.model != "some-project-model"
    if cfg.provider != "nvidia":
        assert "this project asks for nvidia" in capsys.readouterr().err
