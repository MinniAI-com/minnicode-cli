"""What shapes MinniCode here, and where each piece came from (`/instructions`).

Read only: it changes nothing and sends nothing. The always-loaded cost is the interface's O6
count (characters / 4, `memory.compile.tokens`) against its 2,000-token default budget."""

from __future__ import annotations

import os

BUDGET_TOKENS = 2_000  # interface O6: core, index and discipline, by default
_WHOSE = {"user": "yours", "project": "this project's", "profile": "the model profile's"}


def _tokens(text: str) -> int:
    from minni_code.memory.compile import tokens

    return tokens(text)


def _home(path: str) -> str:
    from minni_code.core.eventlog import unhome

    return unhome(path)


def lines(cfg, loaded: set | None = None) -> list:
    from minni_code.core.config import mem_root
    from minni_code.custom import levels, skills
    from minni_code.memory import notes_trust, project

    resolved = levels.resolve(cfg)
    out = ["What shapes MinniCode here (read at session start; /clear reads it again):", ""]
    out.append("Identity (identity.md; # NAME replaces a part, # NAME + adds to it):")
    for slot in levels.SLOTS:
        here = [p for p in resolved.pieces if p.slot == slot]
        said = " + ".join(
            "MinniCode's" if p.level == "built-in" else f"{_WHOSE[p.level]} ({_home(p.path)})"
            for p in here
        )
        out.append(f"  {slot:<21} {said}")
    if not resolved.files:
        out.append(f"  yours: none yet ({_home(levels.user_file())})")
        notes = levels.project_file(cfg)
        if notes:
            out.append(f"  this project's: none yet ({_home(notes)})")
    from minni_code.custom import instructions as standing_mod
    from minni_code.custom import profiles

    model = getattr(cfg, "model", "") or ""
    if resolved.profile:
        out.append(f"  model profile: {resolved.profile} (kept until /clear, even after /model)")
    else:
        out.append(
            f"  model profile: none for {model or 'this model'} ({_home(profiles.folder())})"
        )
    from minni_code.custom import changes

    out.append(f"  discipline profile: {resolved.discipline} (full, routing or none)")
    off = sorted(changes.tools_off(cfg))
    if off:
        out.append(f"  tools off: {', '.join(off)}")
    done = changes.done_lines()
    if done:
        out += ["", "Changed this session (newest first; /instructions undo puts the last back):"]
        out += [f"  {line}" for line in done[:10]]
    skipped = list(resolved.problems)  # a copy: the resolution is pinned for the session
    skipped += [(p.path, p.problem) for p in profiles.find() if p.problem]
    always = _tokens(resolved.text) + _tokens(standing_mod.prompt_block(cfg))
    budget = changes.budget(cfg)
    over = always > budget
    out += [
        "",
        f"Always loaded: about {always:,} tokens a turn for identity, rules and instructions"
        f"{', over' if over else ', within'} the {budget:,}-token budget"
        f"{' (MinniCode itself is near it; keep additions short)' if over else ''}.",
    ]
    user_path = getattr(cfg, "user_memory_path", None)
    user = project.load_user_memory(user_path) if user_path else ""
    if user:
        out.append(f"  Your memory: {_home(str(user_path))}, about {_tokens(user):,} tokens")
    notes = project.load_project_memory(mem_root(cfg), cfg.memory_file)
    if notes:
        out.append(
            f"  Project notes: {_home(os.path.join(mem_root(cfg), cfg.memory_file))}, "
            f"about {_tokens(notes):,} tokens"
        )
    from minni_code.custom import instructions

    standing = instructions.find(cfg)
    out += [
        "",
        f"Standing instructions ({len([i for i in standing if not i.problem])}; "
        "/instructions add <rule> keeps one, /instructions remove <name> drops it):",
    ]
    if not standing:
        out.append("  none yet")
    for item in standing:
        where = "yours" if item.level == "user" else "this project's"
        when = "always" if item.load == "always" else f"when: {', '.join(item.words)}"
        if item.problem:
            out.append(f"  {item.name} ({where}) {item.problem}")
        else:
            out.append(f"  {item.name} ({where}, {when}): {item.text.splitlines()[0][:90]}")
            for kind, pattern in item.checks:
                out.append(f"    enforced: {kind.replace('_', ' ')} '{pattern}'")
    from minni_code.custom import checks as custom_checks
    from minni_code.custom import hooks as custom_hooks

    if custom_checks.FIRED:
        out += ["", "Enforced this session:"]
        for name, kind, what in custom_checks.FIRED[-10:]:
            out.append(f"  {name}: {kind.replace('_', ' ')} stopped {what}")
    hooks, hook_problems = custom_hooks.load()
    out += ["", f"Hooks ({_home(custom_hooks.path())}): {len(hooks) or 'none'}"]
    for hook in hooks:
        fit = " ".join(x for x in (hook.tool, hook.match) if x)
        out.append(f"  {hook.on}{' ' + fit if fit else ''}: {hook.run}")
    out += [f"  {p}" for p in hook_problems]
    found = skills.find(cfg.root)
    usable = [s for s in found if not s.problem and not s.shadowed_by]
    waiting = [s for s in found if s.problem == skills.NOT_ALLOWED]
    out += ["", f"Skills (loaded only when used): {len(usable)} active"]
    for s in usable:
        from minni_code.memory.loader import DELIVERED

        used = " (loaded this session)" if loaded and DELIVERED + s.label in loaded else ""
        out.append(f"  /{s.name} ({s.where}){used}")
    blocked = notes_trust.blocked(cfg)
    if blocked or waiting:
        out += [
            "",
            "Waiting for your yes (this repo's own text; asked before your next message):",
        ]
        for rel in sorted(blocked) or [s.path for s in waiting]:
            out.append(f"  {rel}")
    if skipped:
        out += ["", "Skipped:"]
        out += [f"  {_home(path)}: {problem}" for path, problem in skipped]
    return out


def check_lines(cfg) -> list:
    """/instructions check: what the code enforced this session, and what it cannot tell."""
    from collections import Counter

    from minni_code.custom import checks as custom_checks

    out = ["What held this session:", ""]
    enforced = custom_checks.rules(cfg)
    if not enforced:
        out.append(
            "  No enforced rules. /instructions add --never-run, --never-edit, --require or "
            "--require-tests makes one the code holds."
        )
    reminders = Counter(custom_checks.REMINDED)
    for rule in enforced:
        stopped = [f for f in custom_checks.FIRED if f[0] == rule.name and f[1] == rule.kind]
        if rule.kind.startswith("forbid"):
            said = f"stopped {len(stopped)}"
        else:
            said = f"reminded {reminders[rule.name]}"
        out.append(f"  {rule.name}: {rule.kind.replace('_', ' ')} '{rule.pattern}', {said}")
        for _, _, what in stopped[-3:]:
            out.append(f"      {what}")
    out += [
        "",
        "Rules without an enforced part are followed by the model alone; MinniCode cannot tell",
        "from the text whether it did. A rule you had to repeat is offered for keeping.",
    ]
    return out
