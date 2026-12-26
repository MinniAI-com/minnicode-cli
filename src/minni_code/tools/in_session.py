"""Stand-ins for the tools that need the session: its client, its console, its config. The turn
loop runs the real ones (engine/agent._execute_tool). These are what their records name as the
runner (core/tool_records.py), so a call is checked against the arguments each takes, and the
answer where the session is not reachable."""


def delegate_task(root, task, context=""):
    return "delegate_task is not available here"


def switch_model(root, **kw):
    return "switch_model is not available here"


def list_models(root, **kw):
    return "list_models is not available here"


def change_folder(root, **kw):
    return "change_folder is not available here"


def ask_user(root, **kw):
    return "ask_user is not available here"
