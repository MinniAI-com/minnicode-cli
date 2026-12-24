"""Settings in the terminal and in MinniCode Desktop: every row of the terminal's
/settings is offered by Desktop's Settings too, unless marked for one app; a project's rows
follow the open session's folder there; rows that change only new sessions say so."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli import settings
from minni_code.core.config import Config


def scripted(answers):
    queue = list(answers)
    seen = []

    def driver(title, text, *rest):
        seen.append((title, rest[0] if rest else None))
        return queue.pop(0) if queue else None

    driver.seen = seen
    return driver


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    path = tmp_path / "user" / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def make_state(tmp_path, app=False, project=None):
    buf = io.StringIO()
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path), nvidia_api_key="nvapi-1")
    state = SimpleNamespace(
        console=Console(file=buf, force_terminal=False, width=120),
        cfg=cfg,
        buf=buf,
        save_sessions=True,
        auto=None,
        messages=[{"role": "system", "content": ""}],
    )
    if app:
        state.in_app = True
        state.project_root = project
    return state


def test_every_settings_row_has_a_scope_and_every_scope_a_row():
    rows = {row for _, _, keys in settings.GROUPS for row in keys}
    assert rows == set(settings.HANDLERS) == set(settings.ROW_SCOPE)
    assert set(settings.ROW_SCOPE.values()) <= {"shared", "project", "terminal"}
    assert settings.NEW_SESSIONS_ONLY <= rows


@pytest.mark.usefixtures("claude_plan_on")
def test_the_terminal_offers_every_row_unmarked(tmp_path):
    keys = [key for key, _ in settings.menu_rows(make_state(tmp_path))]
    assert keys == [row for _, _, group in settings.GROUPS for row in group]
    assert not any(
        label.endswith(settings.NEW_SESSIONS_MARK)
        for _, label in settings.menu_rows(make_state(tmp_path))
    )


@pytest.mark.usefixtures("claude_plan_on")
def test_desktop_over_a_project_offers_every_row_and_marks_new_sessions_only(tmp_path):
    rows = dict(settings.menu_rows(make_state(tmp_path, app=True, project=str(tmp_path))))
    assert list(rows) == [row for _, _, group in settings.GROUPS for row in group]
    for key, label in rows.items():
        assert label.endswith(settings.NEW_SESSIONS_MARK) == (key in settings.NEW_SESSIONS_ONLY)


def test_desktop_with_no_session_hides_the_project_rows_and_says_why(tmp_path):
    state = make_state(tmp_path, app=True)
    keys = {key for key, _ in settings.menu_rows(state)}
    assert not keys & {"test_command", "allowed", "auto_mode"}
    groups = dict(settings.group_rows(state))
    assert "open a session" in groups["project"]
    choose = scripted(["project"])  # then Esc closes
    settings.run_settings(state, choose, scripted([]))
    assert settings.NO_PROJECT_NOTE in " ".join(state.buf.getvalue().split())
    assert [title for title, _ in choose.seen] == [settings.MENU_TITLE] * 2


def test_desktop_with_no_session_refuses_a_project_row_picked_directly(tmp_path, user_cfg):
    state = make_state(tmp_path, app=True)
    settings.run_settings(state, scripted(["auto_mode", True]), scripted([]))
    assert state.cfg.auto_mode is False and not user_cfg.exists()


def test_desktop_turning_off_saved_sessions_warns_and_keep_changes_nothing(tmp_path, user_cfg):
    state = make_state(tmp_path, app=True)
    choose = scripted([False, "keep"])
    settings._set_save_sessions(state, choose, scripted([]))
    assert choose.seen[1][0] == "Turn off saving sessions?"
    assert state.save_sessions is True and not user_cfg.exists()


def test_desktop_turning_off_saved_sessions_anyway_saves_it(tmp_path, user_cfg):
    state = make_state(tmp_path, app=True)
    settings._set_save_sessions(state, scripted([False, "off"]), scripted([]))
    assert state.save_sessions is False
    assert json.loads(user_cfg.read_text())["save_sessions"] is False


def test_the_terminal_turns_off_saved_sessions_without_the_warning(tmp_path, user_cfg):
    state = make_state(tmp_path)
    choose = scripted([False])
    settings._set_save_sessions(state, choose, scripted([]))
    assert len(choose.seen) == 1 and state.save_sessions is False


def test_memory_upkeep_is_on_by_default_user_only_and_marked_new_sessions(tmp_path):
    from minni_code.core import config as config_module

    state = make_state(tmp_path)
    assert dict(settings.menu_rows(state))["memory_upkeep"].endswith("on")
    settings._set_memory_upkeep(state, scripted([False]), scripted([]))
    assert config_module.memory_upkeep() is False
    assert json.loads(config_module.USER_CONFIG_PATH.read_text())["memory_upkeep"] is False
    assert dict(settings.menu_rows(state))["memory_upkeep"].split()[2] == "off"
    assert "memory_upkeep" in config_module.USER_ONLY_KEYS
    assert "memory_upkeep" in settings.NEW_SESSIONS_ONLY


def test_the_memory_sections_switch_and_the_settings_row_show_one_value(tmp_path):
    """Desktop's Memory section switch (memory/manage.py) writes the setting this row reads, and
    the row's change is what the section lists: one value, whichever was clicked."""
    from minni_code.memory import manage

    state = make_state(tmp_path, app=True)
    manage.set_upkeep(False)
    assert dict(settings.menu_rows(state))["memory_upkeep"].split()[2] == "off"
    settings._set_memory_upkeep(state, scripted([True]), scripted([]))
    assert manage.listing(None)["upkeep"] is True
    manage.set_upkeep(False)
    assert manage.listing(None)["upkeep"] is False
    assert dict(settings.menu_rows(state))["memory_upkeep"].split()[2] == "off"


def test_a_model_picked_in_settings_is_recorded_for_the_open_session(tmp_path):
    state = make_state(tmp_path, app=True)
    state.client = SimpleNamespace(list_models=lambda: {})  # no catalog: the id is typed
    settings._set_model(state, scripted([]), scripted(["some/model"]))
    assert state.switched_to == ("nvidia", "some/model")
