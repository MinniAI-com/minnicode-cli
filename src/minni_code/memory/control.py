"""
The Control Case switch for measurement: MINNI_CONTROL_CASE=pre-interface
runs this build with MinniCode's memory as it was before the MinniMemory interface, so one bench
run can compare the two on the same build, model and tasks.

Environment only, never a user setting. In the control case:
  - the system prompt opens with the 0.5.0 AlwaysOnMemory (control/AlwaysOnMemory-0.5.0.md,
    copied byte for byte from the minnicode-v0.5.0 tag and pinned by its .sha256);
  - no OnDemandMemory is delivered, MinniCode's own or the project's, and recall_memory does not
    fall back to project modules;
  - the session facts sit at the end of the system prompt, as in 0.5.0, not in an ENVIRONMENT
    turn, so the prompt changes when they do;
  - AGENTS.md/CLAUDE.md are not read.
Tools, safety, approvals and the host request economy are unchanged: those have their own
on/off pairs.
"""

from __future__ import annotations

import os
from functools import lru_cache

CONTROL_ENV = "MINNI_CONTROL_CASE"
PRE_INTERFACE = "pre-interface"
CASES = (PRE_INTERFACE,)


def control_case() -> str:
    """The active control case, or "" for the normal build. An unknown value stops MinniCode,
    so a typo can never run the wrong case silently."""
    value = os.getenv(CONTROL_ENV, "").strip()
    if value and value not in CASES:
        raise SystemExit(
            f"{CONTROL_ENV}={value!r} is not a control case; the only one is {PRE_INTERFACE!r}. "
            f"Unset {CONTROL_ENV} for a normal run."
        )
    return value


def pre_interface() -> bool:
    """True in the pre-interface control case. Never raises: startup already checked the value."""
    return os.getenv(CONTROL_ENV, "").strip() == PRE_INTERFACE


@lru_cache
def always_on_0_5_0() -> str:
    from minni_code.memory.loader import memory_dir

    path = memory_dir() / "control" / "AlwaysOnMemory-0.5.0.md"
    return path.read_text(encoding="utf-8").strip()
