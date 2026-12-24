"""MinniCode's memory: its own agent files (loader.py, AlwaysOnMemory.md, OnDemandMemory/) and
the user's memory layers (project.py). Every name callers imported from the old memory.py
module is re-exported here."""

from minni_code.memory.loader import (
    ENV_ACK,
    REMINDERS,
    _always_on_prompt,
    ensure_environment,
    environment_block,
    is_environment_turn,
    load_system_prompt,
    os_and_shell,
)
from minni_code.memory.project import (
    LOCAL_MEMORY_SUFFIX,
    MAX_MEMORY_FILE_CHARS,
    MAX_NESTED_MEMORY_CHARS,
    MAX_USER_MEMORY_CHARS,
    PROJECT_MEMORY_MAX_LINES,
    PROJECT_SECTIONS,
    REMEMBER_KINDS,
    append_to_section,
    ensure_local_excluded,
    load_local_memory,
    load_project_memory,
    load_user_memory,
    local_memory_file,
    nested_memory_files,
    project_memory_line_count,
    project_template,
)

__all__ = [
    "ENV_ACK",
    "LOCAL_MEMORY_SUFFIX",
    "MAX_MEMORY_FILE_CHARS",
    "MAX_NESTED_MEMORY_CHARS",
    "MAX_USER_MEMORY_CHARS",
    "PROJECT_MEMORY_MAX_LINES",
    "PROJECT_SECTIONS",
    "REMEMBER_KINDS",
    "REMINDERS",
    "_always_on_prompt",
    "append_to_section",
    "ensure_environment",
    "ensure_local_excluded",
    "environment_block",
    "os_and_shell",
    "is_environment_turn",
    "load_local_memory",
    "load_project_memory",
    "load_system_prompt",
    "load_user_memory",
    "local_memory_file",
    "nested_memory_files",
    "project_memory_line_count",
    "project_template",
]
