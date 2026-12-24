"""The model keys live in the OS credential store, not in config.json: on Windows the
file's owner-only mode did nothing, and a sandbox group could read the keys on the machine that
found it. A key moves into the store and leaves the file only once the store gives it back."""

import argparse
import json

import pytest

from minni_code.core import config as config_module
from minni_code.core import keys
from minni_code.install import selfmanage
from minni_code.mcp import tokens
from tests.cases import each_case


class Store:
    def __init__(self, broken=False, lies=False):
        self.data, self.broken, self.lies = {}, broken, lies

    def put(self, key, value):
        if self.broken:
            raise tokens.StoreError("no answer")
        self.data[key] = value

    def get(self, key):
        if self.broken:
            raise tokens.StoreError("no answer")
        return "something else" if self.lies else self.data.get(key)

    def delete(self, key):
        self.data.pop(key, None)


@pytest.fixture
def store(monkeypatch):
    found = Store()
    monkeypatch.setattr(keys, "_system", lambda: found)
    return found


def saved(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_key_in_config_json_moves_into_the_store(tmp_path, store):
    path = tmp_path / "config.json"
    write(path, {"nvidia_api_key": "nvapi-1", "openrouter_api_key": "sk-or-1", "theme": "x"})
    assert sorted(keys.migrate(path)) == ["nvidia_api_key", "openrouter_api_key"]
    assert saved(path) == {"theme": "x"}
    assert keys.get("nvidia_api_key") == "nvapi-1" and keys.get("openrouter_api_key") == "sk-or-1"


def _case_test_a_key_the_store_does_not_give_back_stays_in_the_file(tmp_path, monkeypatch, trouble):
    monkeypatch.setattr(keys, "_system", lambda: Store(**{trouble: True}))
    path = tmp_path / "config.json"
    write(path, {"nvidia_api_key": "nvapi-1"})
    assert keys.migrate(path) == []
    assert saved(path) == {"nvidia_api_key": "nvapi-1"}


def test_a_key_the_store_does_not_give_back_stays_in_the_file(tmp_path, monkeypatch):
    each_case(
        _case_test_a_key_the_store_does_not_give_back_stays_in_the_file,
        "trouble",
        ["broken", "lies"],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_with_no_store_nothing_moves_and_a_new_key_goes_to_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "_system", lambda: None)
    path = tmp_path / "config.json"
    write(path, {"nvidia_api_key": "nvapi-1"})
    assert keys.migrate(path) == []
    assert keys.put("openrouter_api_key", "sk-or-2", path) == "MinniCode's settings file"
    assert saved(path) == {"nvidia_api_key": "nvapi-1", "openrouter_api_key": "sk-or-2"}
    assert keys.get("openrouter_api_key") == ""


def test_a_new_key_goes_to_the_store_and_never_into_the_file(tmp_path, store):
    path = tmp_path / "config.json"
    write(path, {"nvidia_api_key": "old"})
    assert keys.put("nvidia_api_key", "nvapi-new", path) == "your system's credential store"
    assert saved(path) == {}
    assert keys.get("nvidia_api_key") == "nvapi-new"


def test_a_session_reads_the_key_from_the_store(tmp_path, store, monkeypatch):
    for name in ("MINNI_NVIDIA_API_KEY", "MINNI_OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    store.data["provider-key/nvidia_api_key"] = "nvapi-stored"
    cfg = config_module.load_config(argparse.Namespace(), user_config_path=tmp_path / "config.json")
    assert cfg.nvidia_api_key == "nvapi-stored"


def test_the_environment_still_wins_over_the_store(tmp_path, store, monkeypatch):
    store.data["provider-key/nvidia_api_key"] = "nvapi-stored"
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "nvapi-env")
    cfg = config_module.load_config(argparse.Namespace(), user_config_path=tmp_path / "config.json")
    assert cfg.nvidia_api_key == "nvapi-env"


def test_launch_moves_the_real_config_files_keys(tmp_path, store, monkeypatch):
    path = tmp_path / "config.json"
    write(path, {"openrouter_api_key": "sk-or-1"})
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", path)
    monkeypatch.delenv("MINNI_OPENROUTER_API_KEY", raising=False)
    cfg = config_module.load_config(argparse.Namespace())
    assert cfg.openrouter_api_key == "sk-or-1"
    assert "openrouter_api_key" not in saved(path)


def test_a_purge_forgets_the_keys_in_the_store(store, tmp_path):
    store.data["provider-key/nvidia_api_key"] = "nvapi-1"
    selfmanage._forget_mcp_sign_ins(tmp_path, lambda line: None)
    assert store.data == {}


def _case_test_a_home_named_for_a_rig_never_touches_the_shared_store(monkeypatch, tmp_path, name):
    monkeypatch.setattr(tokens, "_system_store", lambda: Store())
    monkeypatch.delenv("MINNI_CODE_HOME", raising=False)
    monkeypatch.delenv("MINNICODE_WORKSPACE", raising=False)
    assert keys._system() is not None  # the person's own home uses the store
    monkeypatch.setenv(name, str(tmp_path))
    assert keys._system() is None


def test_a_home_named_for_a_rig_never_touches_the_shared_store(monkeypatch, tmp_path):
    each_case(
        _case_test_a_home_named_for_a_rig_never_touches_the_shared_store,
        "name",
        ["MINNI_CODE_HOME", "MINNICODE_WORKSPACE"],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_tests_never_reach_the_real_store():
    assert keys._system() is None  # conftest sets MINNI_CODE_TOKEN_STORE=file
