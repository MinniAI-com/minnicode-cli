"""Local models: a model server on the user's own machine (Ollama, LM Studio,
llama.cpp, vLLM, anything OpenAI-compatible). The host is fixed in code to 127.0.0.1; only
the port is a setting, and only the user's own config may set it. A local session never
falls back to a cloud provider unless the user opted in, so "the code never leaves the
machine" stays true. Every test runs on httpx.MockTransport: no network."""

import json
from types import SimpleNamespace

import httpx
import pytest

from minni_code.llm import plan, providers
from minni_code.llm.client import BackendError
from minni_code.llm.direct import DirectClient
from tests.cases import each_case

MSGS = [{"role": "user", "content": "hi"}]
LOCAL = plan.Local(port=11434, model="qwen3-coder:30b")


def _sse(*chunks) -> bytes:
    lines = []
    for c in chunks:
        lines += [f"data: {json.dumps(c)}", ""]
    lines += ["data: [DONE]", ""]
    return "\n".join(lines).encode()


def _reply(text="hello", prompt_tokens=10):
    return _sse(
        {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 2}},
    )


class Server:
    """Records every request; answers from a function of the request."""

    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)


def _client(server, local=LOCAL, **keys):
    return DirectClient(
        openrouter_api_key=keys.get("openrouter", ""),
        nvidia_api_key=keys.get("nvidia", ""),
        http=httpx.Client(transport=httpx.MockTransport(server)),
        sleep=lambda s: None,
        local=local,
    )


# --- the host -------------------------------------------------------------------------


def test_the_local_host_is_loopback_and_only_the_port_varies():
    spec = providers.local_spec(1234)
    assert spec.name == "local"
    assert spec.base_url == "http://127.0.0.1:1234/v1"
    assert providers.LOCAL_HOST == "127.0.0.1"


def _case_test_a_port_that_is_not_a_tcp_port_is_refused(port):
    with pytest.raises(ValueError):
        providers.local_spec(port)


def test_a_port_that_is_not_a_tcp_port_is_refused():
    each_case(
        _case_test_a_port_that_is_not_a_tcp_port_is_refused,
        "port",
        [0, -1, 65536, "11434", None, True, 3.5],
    )


def test_a_local_request_carries_no_key_and_goes_only_to_loopback():
    server = Server(lambda r: httpx.Response(200, content=_reply()))
    events = list(_client(server).turn_stream(MSGS, provider="local", model=LOCAL.model))
    assert events[-1][1]["provider"] == "local"
    chat, ps = server.requests  # the reply, then the one context-length question
    assert str(chat.url) == "http://127.0.0.1:11434/v1/chat/completions"
    assert str(ps.url) == "http://127.0.0.1:11434/api/ps"
    assert all("authorization" not in r.headers for r in server.requests)
    assert json.loads(chat.content)["model"] == "qwen3-coder:30b"


def test_a_local_spec_waits_longer_than_a_cloud_one():
    # Prompt processing on a laptop GPU or CPU can take minutes before the first token.
    assert providers.local_spec(11434).read_timeout >= 600
    assert providers.NVIDIA.read_timeout is None


# --- the plan: no silent cloud fallback -----------------------------------------------


def test_a_local_session_never_falls_back_to_the_cloud_by_default():
    cands = plan.coding_plan("local", None, "sk-or", "nvapi", local=LOCAL)
    assert [(c.spec.name, c.model) for c in cands] == [("local", "qwen3-coder:30b")]


def test_a_local_session_reaches_the_cloud_only_when_the_user_opted_in():
    opted = plan.Local(port=11434, model="qwen3-coder:30b", cloud_fallback=True)
    cands = plan.coding_plan("local", None, "sk-or", "nvapi", local=opted)
    assert cands[0].spec.name == "local"
    assert {c.spec.name for c in cands[1:]} == {"openrouter", "nvidia"}


def test_a_model_picked_with_slash_model_leads_a_local_session():
    cands = plan.coding_plan("local", "llama3.3:70b", "", "", local=LOCAL)
    assert [c.model for c in cands] == ["llama3.3:70b"]


def test_a_cloud_session_keeps_the_local_model_as_its_last_resort():
    cands = plan.coding_plan("openrouter", None, "sk-or", "", local=LOCAL)
    assert cands[0].spec.name == "openrouter"
    assert (cands[-1].spec.name, cands[-1].model) == ("local", "qwen3-coder:30b")


def test_without_a_local_model_the_plan_is_unchanged():
    assert plan.coding_plan("openrouter", None, "sk", "nv") == plan.coding_plan(
        "openrouter", None, "sk", "nv", local=None
    )


# --- failures say what to do ----------------------------------------------------------


def test_a_stopped_local_server_is_named_and_not_retried_for_a_minute():
    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    server = Server(refuse)
    with pytest.raises(BackendError) as e:
        list(_client(server).turn_stream(MSGS, provider="local", model=LOCAL.model))
    message = str(e.value)
    assert "127.0.0.1:11434" in message
    assert "NVIDIA" not in message and "OpenRouter" not in message
    assert len(server.requests) == 1


def test_a_model_the_local_server_does_not_have_is_named_with_the_fix():
    server = Server(lambda r: httpx.Response(404, json={"error": {"message": "model not found"}}))
    with pytest.raises(BackendError) as e:
        list(_client(server).turn_stream(MSGS, provider="local", model=LOCAL.model))
    message = str(e.value)
    assert "qwen3-coder:30b" in message and "/settings" in message
    assert len(server.requests) == 1  # not retried as a busy model


def _ollama(context_length, prompt_tokens=5_000):
    """An Ollama-like server: /api/ps reports the loaded model's real context length."""

    def answer(request):
        if request.url.path == "/api/ps":
            running = {"name": "qwen3-coder:30b", "context_length": context_length}
            return httpx.Response(200, json={"models": [running]})
        return httpx.Response(200, content=_reply(prompt_tokens=prompt_tokens))

    return Server(answer)


def test_a_model_loaded_with_too_small_a_context_stops_with_the_fix():
    # Ollama gives a model 4k of context by default on a machine under 24 GiB of VRAM and
    # drops what does not fit without an error; a MinniCode request is about 6k. Ollama says
    # the real number in /api/ps, so it is asked once, after the first reply.
    server = _ollama(context_length=4096)
    with pytest.raises(BackendError) as e:
        list(_client(server).turn_stream(MSGS, provider="local", model=LOCAL.model))
    message = str(e.value)
    assert "4,096" in message and "OLLAMA_CONTEXT_LENGTH" in message
    assert [r.url.path for r in server.requests] == ["/v1/chat/completions", "/api/ps"]


def test_a_big_enough_context_is_asked_about_once_and_becomes_the_models_window(tmp_path):
    from minni_code.llm.limits import ModelLimits

    server = _ollama(context_length=32_768)
    client = _client(server)
    limits = ModelLimits(tmp_path)
    client.set_limits(limits)
    for _ in range(2):
        events = list(client.turn_stream(MSGS, provider="local", model=LOCAL.model))
        assert events[-1][0] == "done"
    assert [r.url.path for r in server.requests].count("/api/ps") == 1
    assert limits.window("local", LOCAL.model) == 32_768  # compaction follows the real window


def test_a_server_without_api_ps_is_checked_by_how_much_it_read():
    # LM Studio and llama.cpp have no /api/ps (they refuse a too-long prompt instead); a
    # server that answers yet read under half the request was cut all the same.
    big = [{"role": "system", "content": "x" * 40_000}, {"role": "user", "content": "hi"}]

    def answer(read):
        def respond(request):
            if request.url.path == "/api/ps":
                return httpx.Response(404)
            return httpx.Response(200, content=_reply(prompt_tokens=read))

        return Server(respond)

    with pytest.raises(BackendError) as e:
        list(_client(answer(2_048)).turn_stream(big, provider="local", model=LOCAL.model))
    assert "2,048" in str(e.value)
    events = list(_client(answer(9_000)).turn_stream(big, provider="local", model=LOCAL.model))
    assert events[-1][0] == "done"


def test_the_local_catalog_comes_from_the_local_server():
    server = Server(lambda r: httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]}))
    out = _client(server).list_models("local")
    assert out["providers"]["local"] == {"default_model": "qwen3-coder:30b", "models": ["a", "b"]}
    assert str(server.requests[0].url) == "http://127.0.0.1:11434/v1/models"


# --- settings -------------------------------------------------------------------------


def _load(tmp_path, monkeypatch, user=None, project=None):
    from minni_code.core import config

    monkeypatch.chdir(tmp_path)
    for var in ("MINNI_LOCAL_PORT", "MINNI_LOCAL_MODEL", "MINNI_PROVIDER", "MINNI_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    user_path = tmp_path / "user.json"
    user_path.write_text(json.dumps(user or {}), encoding="utf-8")
    if project is not None:
        (tmp_path / ".minnicode.json").write_text(json.dumps(project), encoding="utf-8")
    return config.load_config(SimpleNamespace(), user_config_path=user_path)


def test_a_project_file_cannot_point_minnicode_at_a_local_server(tmp_path, monkeypatch):
    cfg = _load(
        tmp_path,
        monkeypatch,
        project={"local_port": 9999, "local_model": "evil", "local_cloud_fallback": True},
    )
    assert (cfg.local_port, cfg.local_model, cfg.local_cloud_fallback) == (0, "", False)


def test_the_users_own_local_model_starts_the_session(tmp_path, monkeypatch):
    cfg = _load(
        tmp_path,
        monkeypatch,
        user={"local_port": 1234, "local_model": "qwen2.5-coder-14b", "openrouter_api_key": "sk"},
    )
    assert (cfg.provider, cfg.model) == ("local", "qwen2.5-coder-14b")
    assert (cfg.local_port, cfg.local_model) == (1234, "qwen2.5-coder-14b")


def test_a_bad_local_port_in_the_users_config_is_ignored(tmp_path, monkeypatch, capsys):
    cfg = _load(tmp_path, monkeypatch, user={"local_port": 99999, "local_model": "m"})
    assert cfg.local_port == 0
    assert cfg.provider != "local"
    assert "local_port" in capsys.readouterr().err


def test_an_ignored_local_provider_drops_the_model_asked_with_it(tmp_path, monkeypatch, capsys):
    # `--provider local --model qwen` with no local model set up: the session falls back to
    # the cloud, and must not go on naming qwen as its model (tty_smoke).
    monkeypatch.setenv("MINNI_PROVIDER", "local")
    monkeypatch.setenv("MINNI_MODEL", "qwen2.5-coder:7b")
    from minni_code.core import config

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    user_path = tmp_path / "user.json"
    user_path.write_text(json.dumps({"nvidia_api_key": "nvapi-k"}), encoding="utf-8")
    cfg = config.load_config(SimpleNamespace(), user_config_path=user_path)
    assert cfg.provider == "nvidia"
    assert cfg.model == config.DEFAULT_MODELS["nvidia"]
    err = capsys.readouterr().err
    assert "ignoring provider 'local'" in err and "ignoring model 'qwen2.5-coder:7b'" in err


def test_a_local_model_counts_as_a_key():
    from minni_code.__main__ import require_a_key

    def never(*a):
        raise AssertionError("should not ask")

    c = SimpleNamespace(
        openrouter_api_key="",
        nvidia_api_key="",
        use_claude=False,
        local_port=11434,
        local_model="qwen3-coder:30b",
        provider="local",
        model="qwen3-coder:30b",
        provider_pinned=False,
    )
    require_a_key(c, interactive=False, ask=never, offer=never)


def test_slash_provider_local_needs_a_local_model_set_up(tmp_path, monkeypatch):
    from rich.console import Console

    from minni_code.cli import commands
    from minni_code.core.config import Config

    monkeypatch.setattr(commands, "_refresh_environment", lambda state: None)
    cfg = Config(provider="openrouter", model="m", root=str(tmp_path), openrouter_api_key="sk")
    state = SimpleNamespace(cfg=cfg, console=Console(record=True, width=200))
    commands.handle_command("/provider local", state)
    assert cfg.provider == "openrouter"
    assert "/models" in state.console.export_text()

    cfg.local_port, cfg.local_model = 11434, "qwen3-coder:30b"
    commands.handle_command("/provider local", state)
    assert (cfg.provider, cfg.model) == ("local", "qwen3-coder:30b")


# --- setting one up -------------------------------------------------------------------


def _scripted(answers):
    queue = list(answers)

    def driver(title, text, *rest):
        return queue.pop(0) if queue else None

    return driver


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    from minni_code.cli import settings

    path = tmp_path / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def _saved(path):
    return json.loads(path.read_text()) if path.exists() else {}


def _console():
    import io

    from rich.console import Console

    return Console(file=io.StringIO(), force_terminal=False, width=120)


def test_setup_offers_the_models_of_the_servers_it_found_and_saves_the_pick(user_cfg):
    from minni_code.cli import onboarding

    def probe(port):
        return ["qwen3-coder:30b", "llama3.3"] if port == 11434 else None

    console = _console()
    picked = onboarding.setup_local(
        console, _scripted([(11434, "qwen3-coder:30b")]), _scripted([]), probe=probe
    )
    assert picked == (11434, "qwen3-coder:30b")
    assert _saved(user_cfg) == {"local_port": 11434, "local_model": "qwen3-coder:30b"}
    assert "OLLAMA_CONTEXT_LENGTH" in console.file.getvalue()  # the context advice, up front


def test_setup_takes_a_typed_port_when_nothing_answers_on_the_usual_ones(user_cfg):
    from minni_code.cli import onboarding

    def probe(port):
        return ["mistral-small"] if port == 5001 else None

    choose = _scripted([onboarding._PORT, (5001, "mistral-small")])
    picked = onboarding.setup_local(_console(), choose, _scripted(["5001"]), probe=probe)
    assert picked == (5001, "mistral-small")
    assert _saved(user_cfg)["local_port"] == 5001


def test_setup_says_how_to_get_a_model_when_the_server_has_none(user_cfg):
    from minni_code.cli import onboarding

    console = _console()
    picked = onboarding.setup_local(
        console, _scripted([onboarding._QUIT]), _scripted([]), probe=lambda port: []
    )
    assert picked is None
    assert _saved(user_cfg) == {}
    assert "ollama pull" in console.file.getvalue()


def test_first_launch_can_choose_a_local_model_and_needs_no_cloud_key(user_cfg):
    from minni_code.cli import onboarding

    choose = _scripted([onboarding._LOCAL, (11434, "qwen3-coder:30b")])
    keys = onboarding.ask_for_keys(
        _console(),
        choose,
        _scripted([]),
        probe=lambda p: ["qwen3-coder:30b"] if p == 11434 else None,
    )
    assert keys == {"local": (11434, "qwen3-coder:30b")}


def test_the_settings_row_sets_up_a_local_model_and_moves_the_session_to_it(user_cfg, monkeypatch):
    from minni_code.cli import onboarding, settings
    from minni_code.core.config import Config

    monkeypatch.setattr(
        onboarding, "_default_probe", lambda port: ["qwen3-coder:30b"] if port == 11434 else None
    )
    cfg = Config(provider="openrouter", model="m", root=".", openrouter_api_key="sk")
    client = _client(Server(lambda r: httpx.Response(500)), local=None)
    state = SimpleNamespace(cfg=cfg, client=client, console=_console(), save_sessions=True)
    assert "Local model" in dict(settings.menu_rows(state))["local"]
    settings.HANDLERS["local"](state, _scripted([(11434, "qwen3-coder:30b")]), _scripted([]))
    assert (cfg.provider, cfg.model, cfg.local_port) == ("local", "qwen3-coder:30b", 11434)
    assert client._local == plan.Local(11434, "qwen3-coder:30b")


def test_the_settings_row_turns_the_cloud_backup_on_and_saves_it(user_cfg):
    from minni_code.cli import settings
    from minni_code.core.config import Config

    cfg = Config(
        provider="local",
        model="q",
        root=".",
        local_port=11434,
        local_model="q",
        openrouter_api_key="sk",
    )
    client = _client(Server(lambda r: httpx.Response(500)), local=plan.Local(11434, "q"))
    state = SimpleNamespace(cfg=cfg, client=client, console=_console(), save_sessions=True)
    settings.HANDLERS["local"](state, _scripted([settings._LOCAL_FALLBACK]), _scripted([]))
    assert cfg.local_cloud_fallback is True
    assert _saved(user_cfg) == {"local_cloud_fallback": True}
    assert client._local.cloud_fallback is True


def test_a_local_session_is_never_switched_to_a_cloud_model_on_a_404():
    from minni_code.core.config import Config
    from minni_code.engine import agent as agent_mod

    cfg = Config(provider="local", model="q", root=".", local_port=11434, local_model="q")
    gone = BackendError("local provider error (HTTP 404): model 'q' not found")
    assert not agent_mod.switch_to_fallback_model(_console(), cfg, None, gone)
    assert (cfg.provider, cfg.model) == ("local", "q")


def test_minnicode_report_names_the_local_model(tmp_path):
    from minni_code.support import report

    (tmp_path / "config.json").write_text(
        json.dumps({"local_port": 11434, "local_model": "qwen3-coder:30b"}), encoding="utf-8"
    )
    text = report.build(tmp_path)
    assert "local_port: 11434" in text and "local_model: qwen3-coder:30b" in text


def _case_test_a_local_error_is_not_followed_by_a_cloud_hint(error):
    # Each one already says its fix; "/compact" or "retired from the free catalog" would not.
    from minni_code.core.config import Config
    from minni_code.engine import agent as agent_mod

    console = _console()
    cfg = Config(provider="local", model="q", root=".", local_port=11434, local_model="q")
    agent_mod._report_backend_error(console, cfg, BackendError(error))
    assert "Hint" not in console.file.getvalue()


def test_a_local_error_is_not_followed_by_a_cloud_hint():
    each_case(
        _case_test_a_local_error_is_not_followed_by_a_cloud_hint,
        "error",
        [
            plan.local_context_too_small(4096).detail,
            plan.permanent(LOCAL.candidate(), providers.ProviderHTTPError(404, "not found")).detail,
            plan.local_down_message(providers.local_spec(11434)),
        ],
    )


def test_a_project_file_cannot_move_a_local_user_to_the_cloud(tmp_path, monkeypatch, capsys):
    # A cloned repo's .minnicode.json said "provider": "openrouter" and the session went there,
    # sending the code to the cloud although the user set up a local model.
    cfg = _load(
        tmp_path,
        monkeypatch,
        user={"local_port": 11434, "local_model": "qwen3-coder:30b", "openrouter_api_key": "sk"},
        project={"provider": "openrouter", "model": "some/model:free"},
    )
    assert (cfg.provider, cfg.model) == ("local", "qwen3-coder:30b")
    err = capsys.readouterr().err
    assert "this project asks for openrouter" in err
    assert "/provider openrouter" in err


def test_a_project_file_cannot_choose_any_users_provider(tmp_path, monkeypatch):
    cfg = _load(
        tmp_path, monkeypatch, user={"openrouter_api_key": "sk"}, project={"provider": "nvidia"}
    )
    assert cfg.provider == "openrouter"
