"""What this project's saved sessions say about the commands they ran, for memory upkeep's
"command no longer runs" (the narrow rule).
The rule itself is lifecycle.no_longer_runs: this module only counts.

Its input is engine/capture_fields.project_commands: the project's saved sessions, oldest first,
each with the whole commands run in the project's own folder and how the process said each one
ended. The engine reads the session files and passes them in, so this module never imports it.

For each command it gives when it passed (`exit 0`) and when it could not run: `not found`,
exit 126, 127 or 9009, or pytest's exit 4 (wrong usage). Any other exit, from a runner
(tools/runners.py) or anything else, and `declined`, `stopped`, `timed out`, `ok` or `failed`,
says nothing about the command and is left out. Nothing is stored.
"""

from __future__ import annotations

from dataclasses import dataclass, field

_CANNOT_RUN = frozenset({"not found", "exit 126", "exit 127", "exit 9009"})


@dataclass
class Runs:
    """One command's history in this project: one time per session, oldest first."""

    passed: list = field(default_factory=list)  # sessions in which it exited 0
    could_not_run: list = field(default_factory=list)  # sessions in which it could not run


def could_not_run(command: str, outcome: str) -> bool:
    """The command itself is wrong here, by the outcome the process gave."""
    from minni_code.tools import runners

    if outcome in _CANNOT_RUN:
        return True
    return outcome == "exit 4" and runners.is_pytest(command)


def history(logs, wide: bool = False) -> dict:
    """{command: Runs} from `logs`, [(started, [(command, outcome)])]. `wide`, for
    scripts/measure/memory_use.py only: any exit but 0 counts as could not run, the wider rule
    not taken, so it can be revisited with numbers."""
    found: dict = {}
    for started, log in sorted(logs, key=lambda run: run[0]):
        for command, outcome in dict.fromkeys(log):
            runs = found.setdefault(command, Runs())
            if outcome == "exit 0":
                if started not in runs.passed:
                    runs.passed.append(started)
            elif _failed(command, outcome, wide) and started not in runs.could_not_run:
                runs.could_not_run.append(started)
    return {c: runs for c, runs in found.items() if runs.passed or runs.could_not_run}


def _failed(command: str, outcome: str, wide: bool) -> bool:
    if wide and outcome.startswith("exit "):
        return True
    return could_not_run(command, outcome)
