"""Slash commands, undo history, session persistence, config files, one-shot mode."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life, sessions
from minni_code.engine.history import FileHistory
from minni_code.llm.client import BackendError
from minni_code.safety import AutoApprove, confirm_action
from minni_code.tools.fs import ToolError
from tests import fake_keys as fk


def _console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=200), buf


def _cfg(root, **kw) -> Config:
    base = dict(provider="nvidia", model=None, root=str(root))
    base.update(kw)
    return Config(**base)


def _state(root, client=None, messages=None):
    console, buf = _console()
    state = SessionState(
        console=console,
        cfg=_cfg(root, nvidia_api_key=fk.nvidia(), openrouter_api_key=fk.openrouter()),
        client=client,
        auto=AutoApprove(),
        messages=messages or [{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 7, "output_tokens": 3},
        session_id="20260828-120000",
    )
    return state, buf


# --- history / undo ---


def test_undo_restores_previous_bytes(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"old\r\n")
    h = FileHistory()
    h.snapshot(str(tmp_path), "a.txt")
    f.write_bytes(b"new\n")
    h.settle()

    assert h.undo().back == ["a.txt"] and f.read_bytes() == b"old\r\n"
    with pytest.raises(ToolError, match="Nothing to undo"):
        h.undo()


def test_undo_removes_a_created_file(tmp_path):
    h = FileHistory()
    h.snapshot(str(tmp_path), "new.txt")  # did not exist yet
    (tmp_path / "new.txt").write_text("x")
    h.settle()

    assert h.undo().back == ["new.txt"] and not (tmp_path / "new.txt").exists()


def test_execute_tool_snapshots_before_editing(tmp_path):
    (tmp_path / "f.py").write_text("a = 1\n")
    console, _ = _console()
    history = FileHistory()

    agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(files=True),
        "edit_file",
        {"path": "f.py", "old_text": "a = 1", "new_text": "a = 2"},
        history,
    )

    assert (tmp_path / "f.py").read_text() == "a = 2\n"
    assert len(history) == 1
    history.undo()
    assert (tmp_path / "f.py").read_text() == "a = 1\n"


# --- slash commands ---


def test_clear_turns_off_the_guard_on_memory_saves(tmp_path):
    """After a web or MCP read every save asks (safety.silent_save) until /clear drops the
    page with the conversation."""
    state, _ = _state(tmp_path)
    state.auto.read_outside = True
    handle_command("/clear", state)
    assert state.auto.read_outside is False


def test_clear_forgets_the_old_context_size(tmp_path):
    # After /clear the status line kept saying "12.5k context", the size of
    # the conversation just dropped. Like compaction, the size is unknown until the next call.
    state, _ = _state(tmp_path)
    state.stats["context_tokens"] = 12_500
    handle_command("/clear", state)
    assert not state.stats.get("context_tokens")


def test_clear_keeps_only_system_prompt(tmp_path):
    state, buf = _state(
        tmp_path, messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "x"}]
    )

    assert handle_command("/clear", state) is True
    # The placeholder "s" system prompt from _state() is gone: /clear rebuilds
    # a real one from state.cfg and a fresh ENVIRONMENT turn, so a stale
    # provider/model never survives a /clear after switching models.
    assert [m["role"] for m in state.messages] == ["system", "user", "assistant"]
    assert "=== ENVIRONMENT" in state.messages[1]["content"]
    assert state.messages[0]["role"] == "system"
    assert "MinniCode" in state.messages[0]["content"]
    assert "cleared" in buf.getvalue()


def test_cost_and_model_and_provider_commands(tmp_path):
    state, buf = _state(tmp_path)

    handle_command("/cost", state)
    handle_command("/model some/model", state)
    handle_command("/provider cerebras", state)  # not a coding-agent provider
    assert state.cfg.provider != "cerebras"
    handle_command("/provider nvidia", state)
    assert (state.cfg.provider, state.cfg.model) == (
        "nvidia",
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
    )
    handle_command("/model default", state)

    out = buf.getvalue()
    assert "7 in / 3 out" in out
    assert "usage: /provider nvidia|openrouter" in out
    assert state.cfg.model is None and "provider default" in out


def test_model_and_provider_commands_refresh_the_system_prompt(tmp_path):
    # Switching model via /settings updated cfg
    # (and the real API calls) but the system prompt's ENVIRONMENT tail kept
    # naming the old model, so the model confidently misreported its own
    # identity when asked. /model and /provider add a fresh ENVIRONMENT turn;
    # the system prompt itself stays byte-identical.
    state, _ = _state(tmp_path)
    handle_command("/clear", state)
    system = state.messages[0]["content"]

    handle_command("/model moonshotai/kimi-k3", state)
    assert "model: moonshotai/kimi-k3" in state.messages[-2]["content"]

    handle_command("/provider openrouter", state)
    assert "provider: openrouter" in state.messages[-2]["content"]
    assert state.messages[0]["content"] == system


def test_status_in_a_git_repo(repo):
    state, buf = _state(repo)

    handle_command("/status", state)

    out = buf.getvalue()
    assert "branch:   main" in out
    assert "clean working tree" in out
    assert "edits ask, shell ask" in out


def test_status_shows_budget_line_when_the_last_response_carried_one(repo):
    state, buf = _state(repo)
    state.stats["budget"] = {
        "minute_used": 14,
        "minute_limit": 20,
        "day_used": 32,
        "day_limit": 50,
    }

    handle_command("/status", state)

    assert "budget:   14/20 this minute, 32/50 today" in buf.getvalue()


def test_status_omits_budget_line_when_no_turn_has_carried_one_yet(repo):
    state, buf = _state(repo)  # state.stats defaults to {} -- no turn completed this session

    handle_command("/status", state)

    assert "budget:" not in buf.getvalue()


def test_undo_and_diff_commands(repo):
    state, buf = _state(repo)
    (repo / "hello.txt").write_text("changed\n")
    state.history.snapshot(str(repo), "hello.txt")  # pretend the agent is about to edit
    (repo / "hello.txt").write_text("changed again\n")
    state.history.settle()

    handle_command("/diff", state)
    assert "+changed again" in buf.getvalue()

    handle_command("/undo", state)
    assert (repo / "hello.txt").read_text() == "changed\n"


def test_unknown_and_non_commands(tmp_path):
    state, buf = _state(tmp_path)

    assert handle_command("hello", state) is False
    assert handle_command("/nope", state) is True
    assert "Unknown command /nope" in buf.getvalue()


def test_models_command_reports_backend_errors(tmp_path):
    class _Client:
        def list_models(self):
            raise BackendError("backend down")

    state, buf = _state(tmp_path, client=_Client())
    handle_command("/models", state)
    assert "backend down" in buf.getvalue()


# --- sessions ---


def test_session_save_load_list_latest(tmp_path):
    cfg = _cfg(tmp_path / "proj")
    (tmp_path / "proj").mkdir()
    sdir = tmp_path / "sessions"
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]

    path = sessions.save(
        "20260828-100000", cfg, msgs, {"input_tokens": 1, "output_tokens": 2}, sdir
    )
    sessions.save("20260828-110000", cfg, msgs * 2, {"input_tokens": 5, "output_tokens": 5}, sdir)
    other = _cfg(tmp_path / "other")
    (tmp_path / "other").mkdir()
    sessions.save("20260828-120000", other, msgs, {"input_tokens": 0, "output_tokens": 0}, sdir)

    assert path.name == "20260828-100000.json"
    loaded = sessions.load("20260828-100000", sdir)
    assert loaded["messages"] == msgs and loaded["turns"] == 1
    listed = sessions.list_sessions(sdir)
    assert [s["id"] for s in listed] == ["20260828-120000", "20260828-110000", "20260828-100000"]
    latest = sessions.latest_for_root(str(tmp_path / "proj"), sdir)
    assert latest["id"] == "20260828-110000" and latest["turns"] == 2
    # A malformed id is rejected before it can build a path; a well-formed
    # one that simply is not there is still a FileNotFoundError.
    with pytest.raises(ValueError):
        sessions.load("nope", sdir)
    with pytest.raises(FileNotFoundError):
        sessions.load("20200101-000000", sdir)


def test_session_prune_keeps_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "MAX_SESSIONS_KEPT", 2)
    sdir = tmp_path / "s"
    cfg = _cfg(tmp_path)
    for i in range(4):
        sessions.save(f"2026082{i}-000000", cfg, [], {"input_tokens": 0, "output_tokens": 0}, sdir)
    assert sorted(p.name for p in sdir.glob("*.json")) == [
        "20260822-000000.json",
        "20260823-000000.json",
    ]


def test_fleet_agents_sessions_are_not_the_developers(tmp_path, monkeypatch):
    # Nine fleet agents filled Desktop's "Earlier" list and the Safe Room folder list, and
    # each pushed one of the developer's own sessions out of the kept 50.
    monkeypatch.setattr(sessions, "MAX_SESSIONS_KEPT", 2)
    sdir = tmp_path / "s"
    mine = _cfg(tmp_path)
    agent = _cfg(tmp_path)
    agent.root = str(tmp_path / "p" / ".minnicode" / "worktrees" / "fleet-x-a")
    usage = {"input_tokens": 0, "output_tokens": 0}
    sessions.save("20260820-000000", mine, [], usage, sdir)
    sessions.save("20260821-000000", mine, [], usage, sdir)
    for i in range(3):
        sessions.save(f"2026082{i + 2}-000000", agent, [], usage, sdir)
    assert [e["id"] for e in sessions.list_sessions(sdir)] == ["20260821-000000", "20260820-000000"]
    assert len(sessions.list_sessions(sdir, children=True)) == 4  # two of each kept


# --- config files ---


def test_config_file_precedence(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for var in ("MINNI_BACKEND_URL", "MINNI_API_KEY", "MINNI_PROVIDER", "MINNI_MODEL"):
        monkeypatch.delenv(var, raising=False)
    user_cfg = tmp_path / "user.json"
    # provider/model here are a stale pick from an older version (a /settings
    # choice used to persist); both must be ignored now, from the user file only.
    user_cfg.write_text(
        json.dumps({"provider": "cerebras", "model": "user-model", "test_command": "pytest -q"})
    )
    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"model": "project-model", "auto_approve_edits": True})
    )
    config_module.trust_project(str(tmp_path), user_cfg)
    args = SimpleNamespace(backend_url=None, api_key=None, provider=None, model=None)

    cfg = config_module.load_config(args, user_config_path=user_cfg)

    assert cfg.provider == config_module.DEFAULT_PROVIDER  # user file's "cerebras" ignored
    # A project file no longer pins a model: the user's choice wins.
    assert cfg.model == config_module.DEFAULT_MODELS[cfg.provider]
    assert cfg.auto_approve_edits is True
    assert cfg.test_command == "pytest -q"
    assert cfg.memory_file == "MINNI.md"

    monkeypatch.setenv("MINNI_MODEL", "env-model")
    assert config_module.load_config(args, user_config_path=user_cfg).model == "env-model"
    args.model = "cli-model"
    assert config_module.load_config(args, user_config_path=user_cfg).model == "cli-model"


def test_config_ignores_broken_files(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".minnicode.json").write_text("{not json")
    args = SimpleNamespace(backend_url=None, api_key=None, provider=None, model=None)
    cfg = config_module.load_config(args, user_config_path=tmp_path / "missing.json")
    assert cfg.provider == config_module.DEFAULT_PROVIDER


# --- safety: --allow-shell ---


def test_allow_shell_flag_auto_approves_shell_only():
    console, buf = _console()
    auto = AutoApprove(shell=True)

    assert confirm_action(console, "run_shell", {"command": "pytest"}, "", auto) is True
    assert "--allow-shell" in buf.getvalue()

    console2, _ = _console()
    console2.input = lambda *a, **k: "n"
    assert confirm_action(console2, "git_push", {}, "", auto) is False


# --- one-shot mode and resume ---


class _EchoClient:
    def __init__(self, *a, **k):
        self.seen = []

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.seen.append([m["role"] for m in messages])
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": "It is four.", "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 3, "output_tokens": 1},
            },
        )


class _FailingClient(_EchoClient):
    def turn_stream(self, *a, **k):
        raise BackendError("no backend")
        yield  # pragma: no cover


def test_one_shot_returns_zero_and_saves(monkeypatch, tmp_path, capsys):
    made = {}

    def make_client(*a, **k):
        made["c"] = _EchoClient()
        return made["c"]

    monkeypatch.setattr(session_life, "DirectClient", make_client)
    monkeypatch.setattr(sessions, "SESSIONS_DIR", tmp_path / "s")

    code = session_life.run_session(_cfg(tmp_path), one_shot="What is 2+2?")

    assert code == 0
    assert "It is four." in capsys.readouterr().out
    assert made["c"].seen == [["system", "user", "assistant", "user"]]
    assert len(list((tmp_path / "s").glob("*.json"))) == 1


def test_one_shot_returns_one_on_failure(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: _FailingClient())

    code = session_life.run_session(_cfg(tmp_path), one_shot="hi", save_sessions=False)

    assert code == 1
    assert "no backend" in capsys.readouterr().out


def test_resume_restores_history_with_fresh_system_prompt(monkeypatch, tmp_path, capsys):
    made = {}

    def make_client(*a, **k):
        made["c"] = _EchoClient()
        return made["c"]

    monkeypatch.setattr(session_life, "DirectClient", make_client)
    saved = {
        "id": "20260828-090000",
        "turns": 1,
        "usage": {"input_tokens": 10, "output_tokens": 2},
        "messages": [
            {"role": "system", "content": "STALE"},
            {"role": "user", "content": "earlier"},
            {"role": "assistant", "content": "ok", "tool_calls": None},
        ],
    }

    code = session_life.run_session(
        _cfg(tmp_path), one_shot="again", resume=saved, save_sessions=False
    )

    assert code == 0
    # system, ENVIRONMENT turn and reply, the saved turn, the new message
    assert made["c"].seen == [["system", "user", "assistant", "user", "assistant", "user"]]
    assert "resumed session 20260828-090000" in capsys.readouterr().out


def test_model_typed_alone_says_what_is_in_use_and_changes_nothing(tmp_path):
    # /model alone used to reset the model to the default.
    state, buf = _state(tmp_path)
    state.cfg.provider, state.cfg.model = "nvidia", "mistralai/mistral-large-4-1t-a52b"
    handle_command("/model", state)
    out = " ".join(buf.getvalue().split())
    assert state.cfg.model == "mistralai/mistral-large-4-1t-a52b"
    assert "Model:" in out and "/model <name> switches" in out and "/models list shows them" in out


def test_provider_typed_alone_says_what_is_in_use_and_changes_nothing(tmp_path):
    # /provider alone used to print a usage error.
    state, buf = _state(tmp_path)
    state.cfg.provider = "nvidia"
    handle_command("/provider", state)
    out = " ".join(buf.getvalue().split())
    assert state.cfg.provider == "nvidia"
    assert "Provider: nvidia" in out and "/provider nvidia|openrouter" in out
    assert "usage" not in out.lower()


def test_no_model_chosen_is_named_as_the_providers_default():
    from minni_code.cli import ui

    assert ui.model_status("nvidia", None) == ui.model_status(
        "nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"
    )
    assert "default" not in ui.model_status("nvidia", None)


def test_a_saved_sessions_turns_leave_out_minnicodes_own_environment_turn(tmp_path):
    # One real turn after /clear resumed as "2 earlier turn(s)": the
    # ENVIRONMENT message MinniCode adds counted as one of yours.
    from minni_code.memory import loader

    cfg = SimpleNamespace(root=str(tmp_path), provider="local", model="m")
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": loader.ENV_START + "\nfacts"},
        {"role": "assistant", "content": "Noted the session facts."},
        {"role": "user", "content": "change one to two"},
        {"role": "assistant", "content": "Done."},
    ]
    sid = "20261118-100000-bbbb2222"
    sessions.save(sid, cfg, messages, {}, tmp_path)
    assert sessions.load(sid, tmp_path)["turns"] == 1


def _agent_edit(state, root, path, text):
    """An agent's file change: snapshot, write, settle, as the file tools do."""
    state.history.snapshot(str(root), path)
    (root / path).write_text(text)
    state.history.settle()


def test_undo_puts_back_the_whole_last_turn_and_says_what_was_committed(repo):
    """/go changed core.py and the tests, the work was committed, and /undo put
    back only the tests: the suite failed and nothing said core.py was still changed."""
    import subprocess

    state, buf = _state(repo)
    (repo / "core.py").write_text("v1\n")
    (repo / "test_core.py").write_text("t1\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "v1"], cwd=repo, check=True)
    state.turn_marks[1] = state.history.begin_turn()  # the turn that changes both files
    _agent_edit(state, repo, "core.py", "v2\n")
    _agent_edit(state, repo, "test_core.py", "t2\n")
    subprocess.run(["git", "commit", "-qam", "v2"], cwd=repo, check=True)
    state.turn_marks[2] = state.history.begin_turn()  # "commit this", then /undo: no changes
    handle_command("/undo", state)
    assert (repo / "core.py").read_text() == "v1\n"
    assert (repo / "test_core.py").read_text() == "t1\n"
    out = " ".join(buf.getvalue().split())
    assert "Undid the last changes to 2 files: core.py, test_core.py." in out
    assert "had been committed since, so git now shows them as changed" in out


def test_undo_goes_back_one_turn_at_a_time(repo):
    state, buf = _state(repo)
    state.turn_marks[1] = state.history.begin_turn()
    _agent_edit(state, repo, "hello.txt", "one\n")
    state.turn_marks[2] = state.history.begin_turn()
    _agent_edit(state, repo, "hello.txt", "two\n")
    _agent_edit(state, repo, "new.txt", "x\n")
    handle_command("/undo", state)
    assert (repo / "hello.txt").read_text() == "one\n" and not (repo / "new.txt").exists()
    handle_command("/undo", state)
    assert (repo / "hello.txt").read_text() == "hi\n"
    assert "committed" not in buf.getvalue()  # nothing was committed in between
    handle_command("/undo", state)
    assert "Nothing to undo" in buf.getvalue()
