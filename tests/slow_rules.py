"""Which tests the `ui` and `slow` markers cover (conftest.pytest_collection_modifyitems).

A plain local `pytest` skips the `slow` tests (pyproject addopts `-m "not slow"`);
`pytest -m ""` runs everything, as CI and a release do. A safety
test is never `slow`, so every local run has the jail, key, credential, report and approval
checks (`tests/repo/test_slow_list.py`).
"""

import re

SLOW_S = 1.0  # seconds: setup, call and teardown together, in a timed run

# The screen and input tests: `pytest -m ui` while changing the terminal's layout.
UI_FILES = frozenset(
    {
        "test_ui.py",
        "test_ui_edge_cases.py",
        "test_ui_usertest.py",
        "test_tui.py",
        "test_theme_nebula.py",
        "test_prompt_at_bottom.py",
        "test_tester_feedback.py",
        "test_terminal_walk.py",
        "test_ux_walk.py",
        "test_cursor_rows.py",
        "test_banner_logo.py",
        "test_slash_menu.py",
        "test_menu_wrong_entry.py",
        "test_busy_indicator.py",
        "test_input_editor.py",
        "test_models_screen.py",
        "test_approval_typing.py",
        "test_agent_loop_workflows.py",
        "test_failed_call_lines.py",
    }
)

# Files whose tests always run: the shell jail, keys and credentials, reports, approval and
# auto mode, the file tools' refusals, secrets, the network guard, sign-in and self-update.
SAFETY = re.compile(
    r"shell|credential|key|report|approval|safety|security|secret|ssrf|auto_mode|startup_files"
    r"|winacl|winpath|test_fs|root_|account|notes_trust|unsaved|admin_mode|mcp_add|github_token"
    r"|remove_things|saved_rules|fleet_rules|fleet_child_env|fleet_state_writes"
    r"|fleet_outside_saves|safe_room_gate|jail|winuv|selfmanage|company_key|direct_calls"
    r"|claude_provider|web_"
)


def is_ui(nodeid):
    """A file split in two keeps its name plus `_desktop` for Desktop's half."""
    name = nodeid.split("::")[0].rsplit("/", 1)[-1]
    return name in UI_FILES or name.replace("_desktop.py", ".py") in UI_FILES


def is_safety(nodeid):
    return bool(SAFETY.search(nodeid.split("::")[0].rsplit("/", 1)[-1]))
