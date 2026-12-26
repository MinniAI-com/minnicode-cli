"""Replay saved sessions through the stuck-turn detector (engine/stuck.py) and print counts
only. No model call, no network; it only reads.

    python scripts/measure/stuck_turns.py [home or sessions folder] [--list] [--json]
    (default: MinniCode's sessions folder, MINNI_CODE_HOME\\sessions or ~/.minni_code/sessions)

Per message the person sent: its checks (the project's test command, or a listed runner) and
file edits, in order, fed to one detector per threshold (3, 4, 5 and 6 for each signal). A
message with a result compaction cut to a stub (`compaction.EVICTED_MARKER`) is counted apart,
as not judged: the replay sees less than the live turn did. A check passed when the code that
ran it said so: the session's tool log (`capture_fields.LOG_VERSION`) when it lines up with the
messages, else the result's first "exit code: N" line, which MinniCode writes before the output.

`--list` prints, to check each one by hand, the session id, the message number and the signal of
each firing at the default thresholds: never a line of the conversation.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from minni_code.core import tool_records  # noqa: E402
from minni_code.engine import capture_fields, compaction, sessions, stuck  # noqa: E402
from minni_code.memory import loader  # noqa: E402

THRESHOLDS = (3, 4, 5, 6)
EDIT_TOOLS = tool_records.EDITS_TEXT
CHECK_TOOLS = tool_records.RUNS_COMMANDS
_EXIT = re.compile(r"^exit code: (-?\d+)\s*$", re.MULTILINE)
MANY = 5  # the bar's messages: 5 or more checks


def _args(call: dict) -> dict:
    try:
        args = json.loads(((call or {}).get("function") or {}).get("arguments") or "{}")
    except (TypeError, ValueError):
        return {}
    return args if isinstance(args, dict) else {}


def _paths(name: str, args: dict) -> list:
    """The files an edit names, or the pattern it stands for."""
    pattern = tool_records.BY_NAME[name].pattern
    return tool_records.files_named(name, args) or [args.get(pattern or "path")]


def _passed(result: str, logged) -> bool:
    if logged is not None:
        return logged == "exit 0"
    found = _EXIT.search(result or "")
    return bool(found) and found.group(1) == "0"


def _logged_outcomes(data: dict) -> list:
    """The tool log's outcomes for the commands, in order, when the log is the version whose
    outcomes the process handed over; else []."""
    fields = data.get(capture_fields.KEY)
    if not isinstance(fields, dict) or fields.get("log_version") != capture_fields.LOG_VERSION:
        return []
    return [
        str(line.get("outcome") or "")
        for line in fields.get("tool_log") or []
        if isinstance(line, dict) and line.get("tool") in CHECK_TOOLS
    ]


def _command_results(data: dict) -> int:
    names = {}
    for m in data.get("messages") or []:
        for call in m.get("tool_calls") or [] if m.get("role") == "assistant" else []:
            names[(call or {}).get("id")] = ((call or {}).get("function") or {}).get("name")
    return sum(
        1
        for m in data.get("messages") or []
        if m.get("role") == "tool" and names.get(m.get("tool_call_id")) in CHECK_TOOLS
    )


def messages_of(data: dict, test_command: str = "") -> list:
    """[(message number, [steps], judged)] for each message the person sent. A step is
    ("check", passed, output) or ("edit", path)."""
    from minni_code.engine import nudges

    outcomes = _logged_outcomes(data)
    # the log lines up with the messages only when nothing was cut from either: a compaction
    # drops messages the log keeps, and the log keeps its last LOG_MAX lines
    use_log = bool(outcomes) and len(outcomes) == _command_results(data)
    out, steps, judged, number, calls = [], None, True, 0, {}
    command_index = 0
    for m in data.get("messages") or []:
        role, content = m.get("role"), m.get("content")
        text = content if isinstance(content, str) else ""
        if role == "user" and not loader.is_environment_turn(m) and not nudges.is_own_message(text):
            if steps is not None:
                out.append((number, steps, judged))
            number, steps, judged = number + 1, [], True
            continue
        if steps is None:
            continue
        if role == "assistant":
            for call in m.get("tool_calls") or []:
                name = ((call or {}).get("function") or {}).get("name")
                calls[(call or {}).get("id")] = (name, _args(call))
        elif role == "tool":
            name, args = calls.get(m.get("tool_call_id"), (None, {}))
            if name in CHECK_TOOLS:
                logged = None
                if use_log and command_index < len(outcomes):
                    logged = outcomes[command_index]
                command_index += 1
                if text.startswith(compaction.EVICTED_MARKER):
                    judged = False
                    continue
                if name == "run_tests" or stuck.is_check(
                    str(args.get("command") or ""), test_command
                ):
                    steps.append(("check", _passed(text, logged), text))
            elif name in EDIT_TOOLS:
                for path in _paths(name, args):
                    if path:
                        steps.append(("edit", str(path)))
    if steps is not None:
        out.append((number, steps, judged))
    return out


def replay(steps: list, **thresholds) -> str:
    d = stuck.Detector(**thresholds)
    for step in steps:
        got = d.check(step[1], step[2]) if step[0] == "check" else d.edit(step[1])
        if got:
            return got
    return ""


def run(folder: Path) -> dict:
    counts = {
        "sessions": 0,
        "messages": 0,
        "not_judged": 0,
        "with_checks": 0,
        f"with_{MANY}_or_more_checks": 0,
        "fired": {
            sig: {str(n): 0 for n in THRESHOLDS} for sig in (stuck.SAME_ERROR, stuck.SAME_FILE)
        },
    }
    listed = []
    for path in sorted(folder.glob("*.json")):
        if not sessions.valid_session_id(path.stem):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        counts["sessions"] += 1
        for number, steps, judged in messages_of(data):
            counts["messages"] += 1
            if not judged:
                counts["not_judged"] += 1
                continue
            checks = sum(1 for s in steps if s[0] == "check")
            counts["with_checks"] += bool(checks)
            counts[f"with_{MANY}_or_more_checks"] += checks >= MANY
            for n in THRESHOLDS:
                fails = min(stuck.FAILS_BETWEEN, n - 1)
                if replay(steps, error_runs=n, file_edits=10**6) == stuck.SAME_ERROR:
                    counts["fired"][stuck.SAME_ERROR][str(n)] += 1
                if (
                    replay(steps, error_runs=10**6, file_edits=n, fails_between=fails)
                    == stuck.SAME_FILE
                ):
                    counts["fired"][stuck.SAME_FILE][str(n)] += 1
            signal = replay(steps)
            if signal:
                listed.append(
                    {"session": path.stem, "message": number, "signal": signal, "checks": checks}
                )
    return {"counts": counts, "fired_at_defaults": listed}


def _folder(arg) -> Path:
    if arg:
        p = Path(arg)
        return p / "sessions" if (p / "sessions").is_dir() else p
    return sessions.SESSIONS_DIR


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", nargs="?", help="MinniCode's home or a sessions folder")
    ap.add_argument(
        "--list", action="store_true", help="each firing's session id and message number"
    )
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    folder = _folder(args.folder)
    if not folder.is_dir():
        print(f"no sessions folder at {folder}")
        return 2
    result = run(folder)
    if args.json:
        print(json.dumps(result if args.list else {"counts": result["counts"]}, indent=1))
        return 0
    c = result["counts"]
    many = c[f"with_{MANY}_or_more_checks"]
    print(f"sessions: {c['sessions']}; messages: {c['messages']}")
    print(f"  not judged (a result was cut to a stub): {c['not_judged']}")
    print(f"messages with a check: {c['with_checks']}; with {MANY} or more: {many}")
    for signal, by in c["fired"].items():
        print(f"{signal}: " + ", ".join(f"at {n} {k}" for n, k in by.items()))
    if args.list:
        for f in result["fired_at_defaults"]:
            print(f"  {f['session']} message {f['message']}: {f['signal']} ({f['checks']} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
