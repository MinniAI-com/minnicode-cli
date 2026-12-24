"""Model keys from a source plugged in (extensions.KeySource), on a stand-in source: after a typed
key, before a saved one, held in memory, redacted first, and never sent to the provider. With
none plugged in, nothing looks for one."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from minni_code import extensions
from minni_code.core import config as config_module
from minni_code.core import crashreport
from minni_code.core import keys as keys_module
from minni_code.llm import plan, providers
from minni_code.safety import redact

KEY = "plain words no pattern knows"  # only the source itself can find it
TYPED = "nvapi-" + "T" * 64
SAVED = "nvapi-" + "S" * 64


class Source(extensions.KeySource):
    key_status = "a key source"

    def __init__(self):
        self.asked = 0

    def enabled(self):
        return True

    def fetch(self):
        self.asked += 1
        return {"nvidia_api_key": KEY, "openrouter_api_key": KEY}, ""

    def held(self, name):
        return KEY

    def owns(self, key):
        return key == KEY

    def redact(self, text):
        return text.replace(KEY, "[redacted]")

    def route(self, spec, key):
        return replace(spec, base_url="https://source.example/v1") if self.owns(key) else spec


@pytest.fixture
def load(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in ("MINNI_PROVIDER", "MINNI_MODEL", "MINNI_NVIDIA_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("MINNI_OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(keys_module, "saved", lambda name: name == "nvidia_api_key")
    monkeypatch.setattr(keys_module, "get", lambda name: SAVED)

    def run(**args):
        return config_module.load_config(
            SimpleNamespace(**args), user_config_path=tmp_path / "home" / "config.json"
        )

    return run


def test_a_sources_key_comes_after_a_typed_one_and_before_a_saved_one(load):
    source = Source()
    extensions.plug_in_keys(source)
    cfg = load()
    assert (cfg.nvidia_api_key, cfg.openrouter_api_key) == (KEY, KEY)
    assert config_module.plugged_keys(cfg) == ["nvidia_api_key", "openrouter_api_key"]
    cfg = load(nvidia_api_key=TYPED)
    assert (cfg.nvidia_api_key, cfg.openrouter_api_key) == (TYPED, KEY)
    assert config_module.plugged_keys(cfg) == ["openrouter_api_key"]
    asked = source.asked
    load(nvidia_api_key=TYPED, openrouter_api_key="sk-or-v1-" + "b" * 64)
    assert source.asked == asked


def test_with_none_plugged_in_nothing_looks_whatever_the_environment_says(load, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("started a program")

    for name in ("MINNI_KEY_SOURCE", "MINNICODE_DEV", "AWS_PROFILE"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr("subprocess.run", refuse)
    cfg = load()
    assert cfg.nvidia_api_key == SAVED and cfg.openrouter_api_key == ""
    config_module.fill_keys(cfg)
    assert config_module.plugged_keys(cfg) == [] and cfg.keys_note == ""
    source = extensions.keys()
    assert type(source) is extensions.KeySource
    assert (source.enabled(), source.fetch(), source.claude_key()) == (False, ({}, ""), "")
    assert all(
        c.spec.base_url in (providers.NVIDIA.base_url, providers.OPENROUTER.base_url)
        for c in plan.coding_plan(None, None, KEY, KEY)
    )


def test_its_key_is_redacted_everywhere_text_leaves():
    extensions.plug_in_keys(Source())
    text = f"a{KEY}b"
    outs = (crashreport.redact(text), redact.redact(text), redact.clean_output(text))
    assert all(KEY not in out for out in (*outs, redact.clean(text, 200)))


def test_its_key_goes_only_where_the_source_says():
    extensions.plug_in_keys(Source())
    for cand in plan.coding_plan("nvidia", None, TYPED, KEY):
        source_url = cand.spec.base_url == "https://source.example/v1"
        assert source_url == (cand.key == KEY)
