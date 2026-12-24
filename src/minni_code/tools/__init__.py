from minni_code.memory import search as memory_search
from minni_code.tools import (
    chrome,
    customize_tools,
    fix_tools,
    fs,
    git,
    github,
    help_tools,
    instruction_tools,
    look,
    memory_manage,
    memory_tools,
    search,
    shell,
    testing,
    todo,
    web,
)
from minni_code.tools.fs import ToolError
from minni_code.tools.schemas import (
    DANGER_CLASS,
    MCP_TOOL_SCHEMAS,
    TOOL_SCHEMAS,
)

# name -> executor(root, **kwargs) -> str
EXECUTORS = {
    "read_file": fs.read_file,
    "file_outline": fs.file_outline,
    "run_tests": testing.run_tests,
    "list_dir": fs.list_dir,
    "search_files": search.search_files,
    "glob": search.glob,
    "repo_map": search.repo_map,
    "git_status": git.below(lambda root, **kw: git.git_status(root)),
    "git_diff": git.below(git.git_diff),
    "update_todos": todo.update_todos,
    "write_file": fs.write_file,
    "edit_file": fs.edit_file,
    "multi_edit": fs.multi_edit,
    "replace_lines": fs.replace_lines,
    "fetch_url": web.fetch_url,
    "web_search": web.web_search,
    "delete_file": fs.delete_file,
    "move_file": fs.move_file,
    "run_shell": shell.run_shell,
    "chrome": chrome.chrome,
    "stop_background": shell.stop_background,
    "read_output": shell.read_output,
    "look": look.look,
    # Needs the session's client and usage: agent._execute_tool runs the real one
    # (src/minni_code/engine/subagent.py); this entry is the answer where they are not reachable.
    "delegate_task": lambda root, task, context="": "delegate_task is not available here",
    "git_commit": git.below(git.git_commit),
    "git_checkout_branch": git.below(git.git_checkout_branch),
    "git_push": git.below(lambda root, **kw: git.git_push(root)),
    "pr_create": git.below(github.pr_create),
    "recall_memory": memory_tools.recall_memory,
    "search_memory": memory_search.search_memory,
    "save_memory": memory_tools.save_memory,
    "save_instruction": instruction_tools.save_instruction,
    "customize": customize_tools.customize,
    "minnicode_help": help_tools.minnicode_help,
    # Needs the session (its config, its console for the one question): agent._execute_tool
    # runs the real one; this entry is the answer where the session is not reachable.
    "minnicode_state": help_tools.unavailable,
    "minnicode_propose": fix_tools.unavailable,
    "manage_memory": memory_manage.unavailable,
    "switch_model": lambda root, **kw: "switch_model is not available here",
    "list_models": lambda root, **kw: "list_models is not available here",
    "change_folder": lambda root, **kw: "change_folder is not available here",
    "ask_user": lambda root, **kw: "ask_user is not available here",
}

# name -> preview(root, **kwargs) -> str | None, shown before a risky
# tool executes; omitted tools (safe ones) never need a preview.
PREVIEWS = {
    "write_file": fs.preview_write_file,
    "edit_file": fs.preview_edit_file,
    "multi_edit": fs.preview_multi_edit,
    "replace_lines": fs.preview_replace_lines,
    "fetch_url": web.preview_fetch_url,
    "web_search": web.preview_web_search,
    "delete_file": fs.preview_delete_file,
    "move_file": fs.preview_move_file,
    "git_commit": git.below(git.preview_git_commit),
    "git_checkout_branch": git.below(git.preview_git_checkout_branch),
    "git_push": git.below(lambda root, **kw: git.preview_git_push(root)),
    "pr_create": git.below(github.preview_pr_create),
    "save_memory": memory_tools.preview_save_memory,
    "save_instruction": instruction_tools.preview_save_instruction,
    "customize": customize_tools.preview_customize,
    "chrome": chrome.preview_chrome,
}

__all__ = [
    "EXECUTORS",
    "PREVIEWS",
    "DANGER_CLASS",
    "MCP_TOOL_SCHEMAS",
    "TOOL_SCHEMAS",
    "ToolError",
]
