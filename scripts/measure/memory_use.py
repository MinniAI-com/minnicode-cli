"""Saved memories' use, per project.
No model call, no network; it only reads.

    python scripts/measure/memory_use.py [home] [--json]
    (default home: MINNI_CODE_HOME, else MinniCode's home as the installed app finds it)

For each project folder in the home's `projects/` (named by MinniCode's slug of its path):
the sessions counted (memory/usage.py), the memories saved and who saved them, the model's
saves per counted session, the distinct sessions a memory was saved in, recalls per memory,
the memories never recalled, and the memories put away and brought back. The user tier is
listed once, with recalls only (it has no sessions of its own). Read the numbers as a start:
the session count began when this MinniCode first ran with memory upkeep, so a project's
older memories were saved in sessions it never counted.

Corrections, from
the saved sessions in the home's `sessions/`: the memories a correction's note named, how many
of the model's the model then saved again in that session, and how many of the person's it was
asked to tell them about, with any it saved anyway (that one should stay 0).

Commands: the
memories put away and brought back for each reason, the model's memories that name a command the
saved sessions say no longer runs, and those a wider rule (any failing exit)
would also take, so the decision can be revisited with numbers.

Deliveries: the times each
memory was attached to a message on its trigger words, from `usage.json`, and the sessions with a
delivery, from the saved sessions. A delivery shows a trigger matched, not that the memory was
wanted, so it is reported beside recalls and never added to them.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from minni_code.core import config  # noqa: E402
from minni_code.engine import capture_fields  # noqa: E402
from minni_code.memory import (  # noqa: E402
    contradict,
    correction,
    lifecycle,
    loader,
    memorydir,
    usage,  # noqa: E402
)
from minni_code.memory.delivery import SESSION_KEY  # noqa: E402
from minni_code.tools.fs import ToolError  # noqa: E402


def _memories(folder: Path, texts: Optional[dict] = None) -> list[dict]:
    """The memories in `folder`; with `texts`, each one's description and body by name too."""
    out = []
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.md")):
        if not memorydir.SLUG_RE.match(path.stem):
            continue
        try:
            meta, body = memorydir.parse_memory_file(path.read_text(encoding="utf-8"))
        except (OSError, ToolError):
            continue
        if meta.get("name") == path.stem:
            out.append(meta)
            if texts is not None:
                texts[path.stem] = f"{meta.get('description', '')}\n{body}"
    return out


def _commands(home: Path, project: str) -> tuple:
    """This project's command history from the home's saved sessions: the rule's, and the wider
    rule's TE2 turned down (any exit but 0). ({}, {}) when no session of it was saved."""
    for path in sorted((home / "sessions").glob("*.json")):
        try:
            root = json.loads(path.read_text(encoding="utf-8")).get("root")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(root, str) and _project_of(root) == project:
            logs = capture_fields.project_commands(root, home / "sessions")
            return contradict.history(logs), contradict.history(logs, wide=True)
    return {}, {}


def _named_commands(memories: list, texts: dict, commands: dict) -> list:
    """The model's own, unkept memories whose named command no longer runs by `commands`."""
    return sorted(
        m["name"]
        for m in memories
        if m.get("by") == "model"
        and m.get("keep") != "yes"
        and lifecycle.no_longer_runs(m, texts.get(m["name"], ""), commands)
    )


def _use(folder: Path) -> usage.Usage:
    try:
        return usage._parse(json.loads((folder / usage.FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return usage.Usage()


def measure(memory: Path, sessions_counted: bool = True, commands: tuple = ({}, {})) -> dict:
    """One memory folder (a project's `memory/`, or the home's for the user tier). `commands`:
    _commands' pair, for the "command no longer runs" counts."""
    on_demand = memory / memorydir.ON_DEMAND_DIR
    texts: dict = {}
    active = _memories(on_demand, texts)
    away = _memories(on_demand / memorydir.ARCHIVED_DIR)
    use = _use(memory)
    everything = active + away
    by = {"model": 0, "you": 0, "unknown": 0}
    for meta in everything:
        by[meta.get("by") if meta.get("by") in ("model", "you") else "unknown"] += 1
    saved_in = {m.get("session") for m in everything if m.get("by") == "model" and m.get("session")}
    recalls = {m["name"]: (use.of(m["name"]).recalls if use.of(m["name"]) else 0) for m in active}
    delivered = {
        m["name"]: (use.of(m["name"]).delivered if use.of(m["name"]) else 0) for m in active
    }
    brought_back = sorted(n for n, u in use.memories.items() if u.brought_back)
    report = {
        "memories": len(active),
        "put_away": len(away),
        "put_away_reasons": {
            r: sum(1 for m in away if (use.of(m["name"]) or usage.Use()).reason == r)
            for r in usage.REASONS
        },
        "brought_back": brought_back,
        "brought_back_from": {
            r: sum(1 for u in use.memories.values() if u.brought_back and u.back_from == r)
            for r in usage.REASONS
        },
        "saved_by": by,
        "recalls": recalls,
        "never_recalled": sorted(n for n, c in recalls.items() if not c),
        "recalled_share": (
            round(sum(1 for c in recalls.values() if c) / len(active), 2) if active else None
        ),
        "delivered": delivered,
        "deliveries": sum(delivered.values()),
    }
    if sessions_counted:
        narrow, wide = commands
        now = set(_named_commands(active, texts, narrow))
        report["command_no_longer_runs_now"] = sorted(now)
        report["wider_rule_would_also_take"] = sorted(
            set(_named_commands(active, texts, wide)) - now
        )
        report["sessions"] = use.sessions
        report["model_saves_per_session"] = (
            round(by["model"] / use.sessions, 2) if use.sessions else None
        )
        report["sessions_with_a_model_save"] = len(saved_in)
    return report


_NOTE = re.compile(
    "^"
    + re.escape(loader.MEMORY_FENCE + correction.LABEL)
    + r"([a-z0-9-]+) ===\r?\n(.*?)\r?\n"
    + re.escape(loader.MEMORY_END),
    re.MULTILINE | re.DOTALL,
)
_PERSONS = "which the person saved"  # in correction.TELL_THEM only


def _project_of(root: str) -> str:
    """The `projects/` folder name of a session's root, without touching the folder."""
    from minni_code.tools.fs import project_top

    try:
        top = project_top(root)
    except Exception:  # noqa: BLE001 - a folder since deleted keys by its own path
        top = root
    return config._root_slug(top)


def _saved_names(message: dict) -> list[str]:
    names = []
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        if fn.get("name") != "save_memory":
            continue
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(args, dict) and isinstance(args.get("name"), str):
            names.append(args["name"])
    return names


def _one_session(messages: list, counts: dict) -> None:
    """Each memory a note named in this session counts once, as the note asked: saved again
    (the model's) or to tell the person (theirs). A save counts only after the note."""
    asked: dict = {}  # name -> "save" or "tell"
    saved = set()
    for m in messages:
        content = m.get("content")
        if m.get("role") == "user" and isinstance(content, str):
            for name, body in _NOTE.findall(content):
                asked.setdefault(name, "tell" if _PERSONS in body else "save")
        if m.get("role") == "assistant":
            saved.update(n for n in _saved_names(m) if n in asked)
    for name, kind in asked.items():
        counts["noted"] += 1
        if kind == "save":
            counts["resaved"] += name in saved
        else:
            counts["told"] += 1
            counts["persons_saved_anyway"] += name in saved


def corrections(home: Path) -> dict:
    """Per project folder name: the correction notes in the home's saved sessions, and how many
    of those sessions had a delivery."""
    out: dict = {}
    for path in sorted((home / "sessions").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        messages = data.get("messages")
        root = data.get("root")
        if not isinstance(messages, list) or not isinstance(root, str):
            continue
        counts = out.setdefault(
            _project_of(root),
            {
                "noted": 0,
                "resaved": 0,
                "told": 0,
                "persons_saved_anyway": 0,
                "sessions_with_a_delivery": 0,
            },
        )
        _one_session(messages, counts)
        counts["sessions_with_a_delivery"] += bool(data.get(SESSION_KEY))
    return out


def run(home: Path) -> dict:
    projects = {}
    for folder in sorted((home / "projects").glob("*")):
        memory = folder / "memory"
        if memory.is_dir():
            projects[folder.name] = measure(memory, commands=_commands(home, folder.name))
    for name, counts in corrections(home).items():
        if name in projects:
            projects[name]["sessions_with_a_delivery"] = counts.pop("sessions_with_a_delivery")
            projects[name]["corrections"] = counts
    return {"projects": projects, "user": measure(home / "memory", sessions_counted=False)}


def _print(result: dict) -> None:
    def block(name: str, r: dict) -> None:
        print(name)
        if "sessions" in r:
            per = r["model_saves_per_session"]
            print(f"  sessions counted: {r['sessions']}")
            print(f"  model saves per counted session: {per if per is not None else '-'}")
            print(f"  sessions with a model save: {r['sessions_with_a_model_save']}")
        b = r["saved_by"]
        print(
            f"  memories: {r['memories']} in the index, {r['put_away']} put away "
            f"(by the model {b['model']}, by you {b['you']}, unknown {b['unknown']})"
        )
        reasons = ", ".join(f"{k} {v}" for k, v in r["put_away_reasons"].items())
        back = ", ".join(f"{k} {v}" for k, v in r["brought_back_from"].items())
        print(f"  put away: {reasons}; brought back: {len(r['brought_back'])} ({back})")
        if "command_no_longer_runs_now" in r:
            print(
                f"  naming a command that no longer runs: "
                f"{len(r['command_no_longer_runs_now'])}; the wider rule (any failing exit, "
                f"turned down in TE2) would also take {len(r['wider_rule_would_also_take'])}"
            )
        for memory, count in sorted(r["recalls"].items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"    {count:4d}  {memory}")
        print(f"  never recalled: {len(r['never_recalled'])} of {r['memories']}")
        recalled = r["memories"] - len(r["never_recalled"])
        print(f"  recalled at least once: {recalled} of {r['memories']}")
        print(f"  delivered on trigger words: {r['deliveries']} times (not counted as recalls)")
        for memory, count in sorted(r["delivered"].items(), key=lambda kv: (-kv[1], kv[0])):
            if count:
                print(f"    {count:4d}  {memory}")
        if "sessions_with_a_delivery" in r:
            print(f"  sessions with a delivery: {r['sessions_with_a_delivery']}")
        c = r.get("corrections")
        if c:
            print(
                f"  corrections: {c['noted']} memories named, {c['resaved']} saved again by the "
                f"model, {c['told']} of yours to tell you about "
                f"({c['persons_saved_anyway']} of yours saved anyway)"
            )

    for name, r in result["projects"].items():
        block(name, r)
    block("user tier (every project)", result["user"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("home", nargs="?", help="MinniCode's home folder")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.home:
        home = Path(args.home)
    else:
        from minni_code.core.config import user_home_dir

        home = user_home_dir()
    if not home.is_dir():
        print(f"no such folder: {home}", file=sys.stderr)
        return 2
    result = run(home)
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        _print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
